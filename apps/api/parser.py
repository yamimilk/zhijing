import hashlib
import io
import os
from pathlib import Path
import re
import threading
import uuid
import xml.etree.ElementTree as ET
import zipfile
import zlib

from .database import HOME

PARSER_VERSION = "local-v2"
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 10 * 1024 * 1024
MAX_PASSAGES_PER_DOC = 500
MAX_PASSAGE_CHARS = 18000
MAX_PDF_TREE_DEPTH = 64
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


def _decompress_bounded(raw: bytes, max_bytes: int) -> tuple[bytes | None, bool]:
    """Returns (decompressed_bytes_or_none, exceeded_budget)."""
    if max_bytes <= 0:
        return None, True
    decomp = zlib.decompressobj()
    try:
        out = decomp.decompress(raw, max_bytes + 1)
    except zlib.error:
        return None, False
    if len(out) > max_bytes or decomp.unconsumed_tail:
        return None, True
    return out, False


def _has_xref_stream_object(objects: dict[int, bytes]) -> bool:
    for body in objects.values():
        sm = _PDF_STREAM_IN_OBJ_RE.search(body)
        if not sm:
            continue
        dict_header = body[: sm.start()]
        if re.search(rb"/Type\s*/XRef\b", dict_header):
            return True
    return False


def _strip_pdf_comments_and_strings(buf: bytes) -> bytes:
    """Strip PDF %... comments and blank (...) string bodies for structural trailer scanning."""
    out = bytearray()
    i = 0
    n = len(buf)
    paren_depth = 0
    while i < n:
        ch = buf[i]
        if paren_depth > 0:
            if ch == ord("\\") and i + 1 < n:
                i += 2
                continue
            if ch == ord("("):
                paren_depth += 1
            elif ch == ord(")"):
                paren_depth -= 1
                if paren_depth == 0:
                    out.append(ord(")"))
            i += 1
        elif ch == ord("("):
            paren_depth = 1
            out.append(ord("("))
            i += 1
        elif ch == ord("%"):
            while i < n and buf[i] not in (10, 13):
                i += 1
        else:
            out.append(ch)
            i += 1
    return bytes(out)


def _extract_top_level_pdf_dict(tail: bytes, start_idx: int, max_scan: int = 4096) -> bytes | None:
    """Extract only top-level bytes (depth == 1) of a PDF << ... >> dictionary."""
    limit = min(len(tail), start_idx + max_scan)
    if start_idx + 2 > limit or tail[start_idx : start_idx + 2] != b"<<":
        return None
    i = start_idx + 2
    depth = 1
    paren_depth = 0
    top = bytearray()
    while i < limit and depth > 0:
        ch = tail[i]
        if paren_depth > 0:
            if ch == ord("\\") and i + 1 < limit:
                i += 2
                continue
            if ch == ord("("):
                paren_depth += 1
            elif ch == ord(")"):
                paren_depth -= 1
            i += 1
            continue
        if ch == ord("("):
            paren_depth = 1
            i += 1
            continue
        if i + 1 < limit and tail[i : i + 2] == b"<<":
            depth += 1
            i += 2
            continue
        if ch == ord("<"):
            # Skip hexadecimal string literal <...> so trailing > never merges into >>
            i += 1
            while i < limit and tail[i] != ord(">"):
                i += 1
            if i >= limit:
                return None
            i += 1
            if depth == 1:
                top.append(32)
            continue
        if i + 1 < limit and tail[i : i + 2] == b">>":
            depth -= 1
            i += 2
            if depth == 1:
                top.append(32)
            continue
        if depth == 1:
            top.append(ch)
        i += 1
    return bytes(top) if depth == 0 else None


def _resolve_pdf_page_order(
    data: bytes, objects: dict[int, bytes], last_obj_end: int
) -> list[int] | None:
    """Resolve ordered /Type /Page objects strictly from the final revision's trailer /Root."""
    if _has_xref_stream_object(objects) or last_obj_end <= 0:
        return None
    post_obj_tail = data[last_obj_end:]
    if len(post_obj_tail) > 16384:
        post_obj_tail = post_obj_tail[-16384:]
    cleaned_tail = _strip_pdf_comments_and_strings(post_obj_tail)
    trailer_matches = list(re.finditer(rb"(?<![A-Za-z0-9_/])trailer(?![A-Za-z0-9_])", cleaned_tail))
    if not trailer_matches:
        return None
    last_trailer = trailer_matches[-1]
    pos = last_trailer.end()
    while pos < len(cleaned_tail) and cleaned_tail[pos] in b" \t\r\n\x0c":
        pos += 1
    if cleaned_tail[pos : pos + 2] != b"<<":
        return None
    top_level = _extract_top_level_pdf_dict(cleaned_tail, pos)
    if top_level is None:
        return None
    root_match = re.search(rb"/Root\s+(\d+)\s+\d+\s+R", top_level)
    if not root_match:
        return None
    catalog_num = int(root_match.group(1))
    catalog_body = objects.get(catalog_num)
    if catalog_body is None or not re.search(rb"/Type\s*/Catalog\b", catalog_body):
        return None
    pages_match = re.search(rb"/Pages\s+(\d+)\s+\d+\s+R", catalog_body)
    if not pages_match:
        return None
    root_num = int(pages_match.group(1))

    ordered_pages: list[int] = []
    visited: set[int] = set()
    stack: list[tuple[int, int]] = [(root_num, 0)]

    while stack:
        node_num, depth = stack.pop()
        if depth > MAX_PDF_TREE_DEPTH or node_num in visited or node_num not in objects:
            return None
        visited.add(node_num)
        body = objects[node_num]
        if re.search(rb"/Type\s*/Pages\b", body):
            kids_match = re.search(rb"/Kids\s*\[(.*?)\]", body, re.DOTALL)
            if not kids_match:
                return None
            kids = [int(m.group(1)) for m in _PDF_REF_RE.finditer(kids_match.group(1))]
            if not kids:
                return None
            for kid in reversed(kids):
                stack.append((kid, depth + 1))
        elif re.search(rb"/Type\s*/Page\b", body):
            ordered_pages.append(node_num)
        else:
            return None

    return ordered_pages if ordered_pages else None


def _page_content_refs(page_body: bytes) -> list[int]:
    m_arr = re.search(rb"/Contents\s*\[(.*?)\]", page_body, re.DOTALL)
    if m_arr:
        return [int(r.group(1)) for r in _PDF_REF_RE.finditer(m_arr.group(1))]
    m_one = re.search(rb"/Contents\s+(\d+)\s+\d+\s+R", page_body)
    return [int(m_one.group(1))] if m_one else []


def _read_pdf_content_stream(
    ref: int, objects: dict[int, bytes], remaining_budget: list[int]
) -> tuple[bytes | None, str]:
    """Read and decompress a single PDF content stream within document-wide cumulative budget."""
    obj_body = objects.get(ref)
    if obj_body is None:
        return None, "引用内容流对象不存在"
    sm = _PDF_STREAM_IN_OBJ_RE.search(obj_body)
    if not sm:
        return None, "内容流结构无效"
    raw_stream = sm.group(1)
    header = obj_body[: sm.start()]
    filter_match = re.search(rb"/Filter\s*(/\w+|\[[^\]]*\])", header)
    if filter_match:
        filter_spec = filter_match.group(1)
        if filter_spec.startswith(b"["):
            inner = filter_spec[1:-1].strip()
            filters = re.findall(rb"/[A-Za-z0-9]+", inner)
            if not inner or filters != [b"/FlateDecode"] or re.sub(rb"/[A-Za-z0-9]+|\s+", b"", inner):
                return None, "包含未支持的流压缩过滤器"
        elif filter_spec != b"/FlateDecode":
            return None, "包含未支持的流压缩过滤器"
        decoded, exceeded = _decompress_bounded(raw_stream, remaining_budget[0])
        if exceeded:
            return None, "BUDGET_EXCEEDED"
        if decoded is None:
            return None, "Flate 压缩流损坏无法解压"
        remaining_budget[0] -= len(decoded)
        return decoded, ""
    if len(raw_stream) > remaining_budget[0]:
        return None, "BUDGET_EXCEEDED"
    remaining_budget[0] -= len(raw_stream)
    return raw_stream, ""


_pdf_workers = threading.BoundedSemaphore(2)


def _parse_standard_pdf(filename, data):
    import json
    import subprocess
    import sys

    try:
        with _pdf_workers:
            output = subprocess.run([sys.executable, "-I", str(Path(__file__).with_name("pdf_worker.py"))],
                                    env={k: os.getenv(k, "") for k in list(os.environ)
                                         if not k.upper().startswith("ZHIJING_")},
                                    input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    timeout=180, check=True)
        pages = json.loads(output.stdout)
    except (ValueError, OSError, subprocess.SubprocessError):
        return _finalize_passages([], truncated=False, risk_error="PDF 解析失败或超出资源限制，请拆分核查")
    passages = []
    risk = ""
    for n, (text, scanned) in enumerate(pages, 1):
        if scanned or "\ufffd" in text or _DISALLOWED_TEXT_CTRL_RE.search(text):
            risk = "含扫描页、空白或异常字符，OCR 可能有误，请逐页对照原件核查"
        for chunk in _clip_passage(_DISALLOWED_TEXT_CTRL_RE.sub("", text)):
            if not chunk.strip():
                continue
            if len(passages) == MAX_PASSAGES_PER_DOC:
                return _finalize_passages(passages, truncated=True, risk_error=risk)
            passages.append(dict(chapterTitle=Path(filename).stem[:120] or "PDF 正文",
                                 location=_format_location([filename], f"第 {n} 页" + (" · OCR" if scanned else "")),
                                 content=chunk))
    return _finalize_passages(passages, truncated=False, risk_error=risk)


def _parse_pdf(filename: str, data: bytes) -> dict:
    if not data.startswith(b"%PDF-"):
        return {"status": "failed", "error": "文件头无效，不是合法 PDF 文档", "passages": []}
    if re.search(rb"/Encrypt\b", data):
        return {
            "status": "failed",
            "error": "检测到加密 PDF，暂不支持自动解析，请替换为未加密版本",
            "passages": [],
        }
    if re.search(rb"startxref\s+\d+\s+%%EOF", data):
        return _parse_standard_pdf(filename, data)
    if re.search(rb"/Type\s*/ObjStm\b", data):
        return {
            "status": "needs_review",
            "error": "PDF 使用压缩对象流（ObjStm），当前轻量解析器无法可靠核验页码树，已隔离待人工核查或替换",
            "passages": [],
        }

    obj_matches = list(_PDF_OBJ_RE.finditer(data))
    objects = {int(m.group(1)): m.group(2) for m in obj_matches}
    last_obj_end = obj_matches[-1].end() if obj_matches else 0
    ordered_pages = _resolve_pdf_page_order(data, objects, last_obj_end)
    if not ordered_pages:
        return {
            "status": "needs_review",
            "error": "PDF 缺少可核验的 trailer /Root -> /Pages 页树结构或层级过深，已隔离待人工核查或替换",
            "passages": [],
        }

    passages: list[dict] = []
    truncated = False
    remaining_budget = [MAX_UNCOMPRESSED_BYTES]

    for page_no, page_obj_num in enumerate(ordered_pages, start=1):
        page_body = objects[page_obj_num]
        refs = _page_content_refs(page_body)
        page_texts: list[str] = []
        for ref in refs:
            stream_bytes, err = _read_pdf_content_stream(ref, objects, remaining_budget)
            if err == "BUDGET_EXCEEDED":
                return {
                    "status": "needs_review",
                    "error": "PDF 累计解压体积超过安全上限（10 MB），已停止解析并隔离",
                    "passages": [],
                }
            if err or stream_bytes is None:
                return {
                    "status": "needs_review",
                    "error": f"PDF 第 {page_no} 页内容流读取失败（{err}），已隔离待人工核查或替换",
                    "passages": [],
                }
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
