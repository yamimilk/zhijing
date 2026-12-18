import hashlib
import io
import os
from pathlib import Path
import re
import uuid
import xml.etree.ElementTree as ET
import zipfile
import zlib

from .database import HOME

PARSER_VERSION = "local-v1"
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 10 * 1024 * 1024
MAX_PASSAGES_PER_DOC = 500
MAX_PASSAGE_CHARS = 18000
ALLOWED_EXTENSIONS = {".txt", ".md", ".markdown", ".docx", ".pdf"}

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_DISALLOWED_TEXT_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")
_DOCX_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
_PDF_OBJ_RE = re.compile(rb"(\d+)\s+\d+\s+obj\b(.*?)\bendobj", re.DOTALL)
_PDF_STREAM_IN_OBJ_RE = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", re.DOTALL)
_PDF_REF_RE = re.compile(rb"(\d+)\s+\d+\s+R")
_PDF_BT_RE = re.compile(rb"BT\b(.*?)\bET", re.DOTALL)
_PDF_TOKEN_RE = re.compile(
    rb"\(((?:\\.|[^\\()])*)\)\s*Tj|<([0-9A-Fa-f\s]+)>\s*Tj|\[(.*?)\]\s*TJ",
    re.DOTALL,
)
_PDF_ARRAY_ITEM_RE = re.compile(rb"\(((?:\\.|[^\\()])*)\)|<([0-9A-Fa-f\s]+)>")


def new_document_id() -> str:
    return f"doc_{uuid.uuid4().hex[:16]}"


def bytes_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def upload_root() -> Path:
    override = os.getenv("ZHIJING_UPLOAD_DIR", "").strip()
    root = Path(override).resolve() if override else (HOME / "uploads").resolve()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


def sanitize_filename(raw: str) -> tuple[str, str]:
    base = re.split(r"[/\\]", (raw or "").strip())[-1]
    cleaned = _CONTROL_RE.sub("", base).strip()
    if not cleaned or cleaned in {".", ".."}:
        raise ValueError("文件名无效")
    if len(cleaned) > 180:
        raise ValueError("文件名过长（最多 180 个字符）")
    ext = Path(cleaned).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError("仅支持上传 .txt、.md、.markdown、.docx 或 .pdf 文件")
    return cleaned, ext


def store_private_blob(user_id: str, project_id: str, doc_id: str, version: int, data: bytes) -> str:
    root = upload_root()
    target_dir = (root / user_id / project_id).resolve()
    if not target_dir.is_relative_to(root):
        raise ValueError("非法存储路径")
    target_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    blob_name = f"{doc_id}_v{version}.bin"
    target = (target_dir / blob_name).resolve()
    if not target.is_relative_to(root):
        raise ValueError("非法存储路径")
    tmp = target_dir / f".{blob_name}.{uuid.uuid4().hex[:8]}.tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, target)
    return f"{user_id}/{project_id}/{blob_name}"


def delete_private_blob(relpath: str) -> None:
    if not relpath:
        return
    root = upload_root()
    target = (root / relpath).resolve()
    if not target.is_relative_to(root):
        return
    try:
        if target.is_file():
            target.unlink()
    except OSError:
        pass


def _format_location(prefix_parts: list[str], suffix: str, max_len: int = 200) -> str:
    """Always preserve the exact line/paragraph/page suffix when shortening long citations."""
    clean_parts = [p.strip() for p in prefix_parts if p and p.strip()]
    prefix = " · ".join(clean_parts)
    if not prefix:
        return suffix[:max_len]
    sep = " · "
    budget = max_len - len(sep) - len(suffix)
    if budget <= 1:
        return suffix[:max_len]
    if len(prefix) > budget:
        prefix = prefix[: budget - 1] + "…"
    return f"{prefix}{sep}{suffix}"


def _decode_text(data: bytes) -> str | None:
    if b"\x00" in data:
        return None
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


def _clip_passage(text: str) -> list[str]:
    if len(text) <= MAX_PASSAGE_CHARS:
        return [text]
    return [text[i : i + MAX_PASSAGE_CHARS] for i in range(0, len(text), MAX_PASSAGE_CHARS)]


def _finalize_passages(passages: list[dict], *, truncated: bool, risk_error: str = "") -> dict:
    reasons = []
    if risk_error:
        reasons.append(risk_error)
    if truncated:
        reasons.append(f"文档段落超过单次上限（{MAX_PASSAGES_PER_DOC} 段），已截断并标记待人工核查，请拆分文档后重传")
    if reasons:
        return {"status": "needs_review", "error": "；".join(reasons), "passages": passages}
    return {"status": "parsed", "error": "", "passages": passages}


def _parse_txt(filename: str, data: bytes) -> dict:
    decoded = _decode_text(data)
    if decoded is None:
        return {"status": "failed", "error": "无法按 UTF-8 或 GB18030 解码文本，请检查文件编码", "passages": []}
    lines = decoded.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    passages: list[dict] = []
    buf: list[str] = []
    start_line = 0
    truncated = False

    def flush(end_line: int) -> None:
        nonlocal buf, truncated
        text = "\n".join(buf).strip()
        buf = []
        if not text:
            return
        for chunk in _clip_passage(text):
            if len(passages) >= MAX_PASSAGES_PER_DOC:
                truncated = True
                return
            passages.append(
                {
                    "chapterTitle": Path(filename).stem[:120] or "正文",
                    "location": _format_location([filename], f"第 {start_line}–{end_line} 行"),
                    "content": chunk,
                }
            )

    for idx, line in enumerate(lines, start=1):
        if line.strip():
            if not buf:
                start_line = idx
            buf.append(line.rstrip())
        elif buf:
            flush(idx - 1)
    if buf:
        flush(len(lines))

    if not passages:
        return {"status": "failed", "error": "文本文件内容为空", "passages": []}
    return _finalize_passages(passages, truncated=truncated)


def _parse_markdown(filename: str, data: bytes) -> dict:
    decoded = _decode_text(data)
    if decoded is None:
        return {"status": "failed", "error": "无法按 UTF-8 或 GB18030 解码 Markdown 文件", "passages": []}
    lines = decoded.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    headings: list[tuple[int, str]] = []
    passages: list[dict] = []
    buf: list[str] = []
    start_line = 0
    in_fence = False
    truncated = False

    def current_chapter() -> str:
        if not headings:
            return Path(filename).stem[:120] or "正文"
        return " / ".join(title for _, title in headings)[:120]

    def flush(end_line: int) -> None:
        nonlocal buf, truncated
        text = "\n".join(buf).strip()
        buf = []
        if not text:
            return
        chap = current_chapter()
        for chunk in _clip_passage(text):
            if len(passages) >= MAX_PASSAGES_PER_DOC:
                truncated = True
                return
            passages.append(
                {
                    "chapterTitle": chap,
                    "location": _format_location([filename, chap], f"第 {start_line}–{end_line} 行"),
                    "content": chunk,
                }
            )

    for idx, raw_line in enumerate(lines, start=1):
        stripped = raw_line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if not in_fence:
            heading_match = _HEADING_RE.match(stripped)
            if heading_match:
                if buf:
                    flush(idx - 1)
                level = len(heading_match.group(1))
                title = heading_match.group(2).strip()
                headings = [(lvl, t) for lvl, t in headings if lvl < level]
                headings.append((level, title))
                continue
        if stripped:
            if not buf:
                start_line = idx
            buf.append(raw_line.rstrip())
        elif buf:
            flush(idx - 1)
    if buf:
        flush(len(lines))

    if not passages:
        return {"status": "failed", "error": "Markdown 文件未包含可提取的正文段落", "passages": []}
    return _finalize_passages(passages, truncated=truncated)


def _parse_docx(filename: str, data: bytes) -> dict:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return {"status": "failed", "error": "DOCX 文件已损坏或不是有效的压缩归档", "passages": []}

    with zf:
        try:
            info = zf.getinfo("word/document.xml")
        except KeyError:
            return {"status": "failed", "error": "DOCX 缺少 word/document.xml 正文部分", "passages": []}
        if info.flag_bits & 0x1:
            return {"status": "failed", "error": "检测到加密 DOCX，暂不支持自动解析", "passages": []}
        if info.file_size > MAX_UNCOMPRESSED_BYTES:
            return {"status": "failed", "error": "DOCX 正文解压体积超限，已拒绝解析", "passages": []}
        with zf.open(info, "r") as stream:
            xml_bytes = stream.read(MAX_UNCOMPRESSED_BYTES + 1)
        if len(xml_bytes) > MAX_UNCOMPRESSED_BYTES:
            return {"status": "failed", "error": "DOCX 正文解压体积超限，已拒绝解析", "passages": []}

    if b"<!DOCTYPE" in xml_bytes or b"<!ENTITY" in xml_bytes:
        return {"status": "failed", "error": "DOCX 包含不安全的 XML 实体声明，已拦截", "passages": []}

    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return {"status": "failed", "error": "DOCX 正文 XML 解析失败", "passages": []}

    body = root.find("w:body", _DOCX_NS)
    if body is None:
        return {"status": "failed", "error": "DOCX 缺少正文节点", "passages": []}

    current_chapter = Path(filename).stem[:120] or "正文"
    passages: list[dict] = []
    has_table = False
    truncated = False
    para_index = 0

    for child in body:
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "tbl":
            has_table = True
            continue
        if tag != "p":
            continue
        texts = [node.text for node in child.findall(".//w:t", _DOCX_NS) if node.text]
        text = "".join(texts).strip()
        if not text:
            continue
        style_el = child.find("w:pPr/w:pStyle", _DOCX_NS)
        style_val = style_el.attrib.get(f"{{{_DOCX_NS['w']}}}val", "") if style_el is not None else ""
        if style_val and (
            style_val.lower().startswith("heading")
            or style_val.lower() == "title"
            or "标题" in style_val
        ):
            current_chapter = text[:120]
            continue
        para_index += 1
        for chunk in _clip_passage(text):
            if len(passages) >= MAX_PASSAGES_PER_DOC:
                truncated = True
                break
            passages.append(
                {
                    "chapterTitle": current_chapter,
                    "location": _format_location([filename, current_chapter], f"第 {para_index} 段"),
                    "content": chunk,
                }
            )

    if not passages and has_table:
        return {
            "status": "needs_review",
            "error": "DOCX 仅包含复杂表格，按首版约束不自动拆解表格，请核查或替换为纯文本",
            "passages": [],
        }
    if not passages:
        return {"status": "failed", "error": "DOCX 未提取到有效正文段落", "passages": []}
    table_err = "DOCX 包含表格区域，已跳过表格并将提取片段标记为待人工核查" if has_table else ""
    return _finalize_passages(passages, truncated=truncated, risk_error=table_err)


def _unescape_pdf_literal(raw: bytes) -> str | None:
    out = bytearray()
    i = 0
    n = len(raw)
    escapes = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12}
    while i < n:
        ch = raw[i]
        if ch == ord("\\") and i + 1 < n:
            nxt = raw[i + 1]
            if nxt in escapes:
                out.append(escapes[nxt])
                i += 2
            elif nxt in (ord("("), ord(")"), ord("\\")):
                out.append(nxt)
                i += 2
            elif nxt in (10, 13):
                i += 2
                if nxt == 13 and i < n and raw[i] == 10:
                    i += 1
            elif 48 <= nxt <= 55:
                oct_digits = raw[i + 1 : i + 4]
                m = re.match(rb"[0-7]{1,3}", oct_digits)
                if m:
                    out.append(int(m.group(0), 8) & 0xFF)
                    i += 1 + len(m.group(0))
                else:
                    i += 2
            else:
                out.append(nxt)
                i += 2
        else:
            out.append(ch)
            i += 1
    raw_bytes = bytes(out)
    if raw_bytes.startswith(b"\xfe\xff"):
        try:
            text = raw_bytes[2:].decode("utf-16-be")
        except UnicodeDecodeError:
            return None
    else:
        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            return None
    if _DISALLOWED_TEXT_CTRL_RE.search(text) or "\ufffd" in text:
        return None
    return text


def _decode_pdf_hex(raw_hex: bytes) -> str | None:
    cleaned = re.sub(rb"\s+", b"", raw_hex)
    if not cleaned:
        return ""
    if len(cleaned) % 2 == 1:
        cleaned += b"0"
    try:
        decoded_bytes = bytes.fromhex(cleaned.decode("ascii"))
    except ValueError:
        return None
    if decoded_bytes.startswith(b"\xfe\xff"):
        try:
            text = decoded_bytes[2:].decode("utf-16-be")
        except UnicodeDecodeError:
            return None
    else:
        # Strict UTF-8 only; reject CID/custom glyph byte codes (e.g., <00410042> containing NUL)
        if b"\x00" in decoded_bytes:
            return None
        try:
            text = decoded_bytes.decode("utf-8")
        except UnicodeDecodeError:
            return None
    if _DISALLOWED_TEXT_CTRL_RE.search(text) or "\ufffd" in text:
        return None
    return text


def _extract_pdf_text_from_stream(stream_bytes: bytes) -> tuple[list[str], bool]:
    """Returns (pieces, unreliable_encoding)."""
    pieces: list[str] = []
    for bt_match in _PDF_BT_RE.finditer(stream_bytes):
        block = bt_match.group(1)
        block_parts: list[str] = []
        for tok in _PDF_TOKEN_RE.finditer(block):
            lit, hx, arr = tok.group(1), tok.group(2), tok.group(3)
            if lit is not None:
                val = _unescape_pdf_literal(lit)
                if val is None:
                    return [], True
                block_parts.append(val)
            elif hx is not None:
                val = _decode_pdf_hex(hx)
                if val is None:
                    return [], True
                block_parts.append(val)
            elif arr is not None:
                for sub in _PDF_ARRAY_ITEM_RE.finditer(arr):
                    if sub.group(1) is not None:
                        val = _unescape_pdf_literal(sub.group(1))
                    else:
                        val = _decode_pdf_hex(sub.group(2))
                    if val is None:
                        return [], True
                    block_parts.append(val)
        joined = "".join(block_parts).strip()
        if joined:
            pieces.append(joined)
    return pieces, False


def _decompress_bounded(raw: bytes) -> bytes | None:
    decomp = zlib.decompressobj()
    try:
        out = decomp.decompress(raw, MAX_UNCOMPRESSED_BYTES + 1)
    except zlib.error:
        return None
    if len(out) > MAX_UNCOMPRESSED_BYTES or decomp.unconsumed_tail:
        return None
    return out


def _resolve_pdf_page_order(objects: dict[int, bytes]) -> list[int] | None:
    """Resolve ordered /Type /Page object numbers from the PDF page tree."""
    pages_nodes = [
        obj_num
        for obj_num, body in objects.items()
        if re.search(rb"/Type\s*/Pages\b", body)
    ]
    if not pages_nodes:
        return None

    # Find root Pages node (one without /Parent)
    roots = [n for n in pages_nodes if not re.search(rb"/Parent\s+\d+\s+\d+\s+R", objects[n])]
    root_num = roots[0] if roots else pages_nodes[0]

    ordered_pages: list[int] = []
    visited: set[int] = set()

    def walk(node_num: int) -> bool:
        if node_num in visited or node_num not in objects:
            return False
        visited.add(node_num)
        body = objects[node_num]
        if re.search(rb"/Type\s*/Pages\b", body):
            kids_match = re.search(rb"/Kids\s*\[(.*?)\]", body, re.DOTALL)
            if not kids_match:
                return False
            kids = [int(m.group(1)) for m in _PDF_REF_RE.finditer(kids_match.group(1))]
            if not kids:
                return False
            for kid in kids:
                if not walk(kid):
                    return False
            return True
        if re.search(rb"/Type\s*/Page\b", body):
            ordered_pages.append(node_num)
            return True
        return False

    if not walk(root_num) or not ordered_pages:
        return None
    return ordered_pages


def _page_content_streams(page_body: bytes, objects: dict[int, bytes]) -> list[bytes]:
    m_arr = re.search(rb"/Contents\s*\[(.*?)\]", page_body, re.DOTALL)
    if m_arr:
        refs = [int(r.group(1)) for r in _PDF_REF_RE.finditer(m_arr.group(1))]
    else:
        m_one = re.search(rb"/Contents\s+(\d+)\s+\d+\s+R", page_body)
        refs = [int(m_one.group(1))] if m_one else []

    streams: list[bytes] = []
    for ref in refs:
        obj_body = objects.get(ref)
        if obj_body is None:
            continue
        sm = _PDF_STREAM_IN_OBJ_RE.search(obj_body)
        if not sm:
            continue
        raw_stream = sm.group(1)
        header = obj_body[: sm.start()]
        if b"/FlateDecode" in header:
            decoded = _decompress_bounded(raw_stream)
            if decoded is not None:
                streams.append(decoded)
        else:
            streams.append(raw_stream)
    return streams


def _parse_pdf(filename: str, data: bytes) -> dict:
    if not data.startswith(b"%PDF-"):
        return {"status": "failed", "error": "文件头无效，不是合法 PDF 文档", "passages": []}
    if re.search(rb"/Encrypt\b", data):
        return {
            "status": "failed",
            "error": "检测到加密 PDF，暂不支持自动解析，请替换为未加密版本",
            "passages": [],
        }
    if re.search(rb"/Type\s*/ObjStm\b", data):
        return {
            "status": "needs_review",
            "error": "PDF 使用压缩对象流（ObjStm），当前轻量解析器无法可靠核验页码树，已隔离待人工核查或替换",
            "passages": [],
        }

    objects = {int(m.group(1)): m.group(2) for m in _PDF_OBJ_RE.finditer(data)}
    ordered_pages = _resolve_pdf_page_order(objects)
    if not ordered_pages:
        return {
            "status": "needs_review",
            "error": "PDF 缺少可核验的页树（/Pages -> /Page）结构，无法保证页码定位准确，已隔离待人工核查或替换",
            "passages": [],
        }

    passages: list[dict] = []
    truncated = False
    for page_no, page_obj_num in enumerate(ordered_pages, start=1):
        page_body = objects[page_obj_num]
        streams = _page_content_streams(page_body, objects)
        page_texts: list[str] = []
        for stream_bytes in streams:
            texts, unreliable = _extract_pdf_text_from_stream(stream_bytes)
            if unreliable:
                return {
                    "status": "needs_review",
                    "error": f"PDF 第 {page_no} 页包含无法可靠解码的字体或字符编码（如 CID 映射），已隔离待人工核查或替换",
                    "passages": [],
                }
            page_texts.extend(texts)
        combined = "\n".join(page_texts).strip()
        if not combined or not re.search(r"[\u4e00-\u9fffA-Za-z0-9]", combined):
            continue
        for chunk in _clip_passage(combined):
            if len(passages) >= MAX_PASSAGES_PER_DOC:
                truncated = True
                break
            passages.append(
                {
                    "chapterTitle": Path(filename).stem[:120] or "PDF 正文",
                    "location": _format_location([filename], f"第 {page_no} 页"),
                    "content": chunk,
                }
            )

    if not passages:
        return {
            "status": "needs_review",
            "error": "PDF 未提取到可靠连续文本（可能为扫描件、复杂字体编码或复杂版面），已隔离待人工核查或替换",
            "passages": [],
        }
    return _finalize_passages(passages, truncated=truncated)


def parse_document(filename: str, ext: str, data: bytes) -> dict:
    if ext == ".txt":
        return _parse_txt(filename, data)
    if ext in {".md", ".markdown"}:
        return _parse_markdown(filename, data)
    if ext == ".docx":
        return _parse_docx(filename, data)
    if ext == ".pdf":
        return _parse_pdf(filename, data)
    return {"status": "failed", "error": f"不支持的文件扩展名：{ext}", "passages": []}
