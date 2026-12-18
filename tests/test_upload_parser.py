import io
import zipfile
import zlib

from alembic import command
from alembic.config import Config
import sqlalchemy as sa

from apps.api.database import ROOT, upgrade, user_progress
from apps.api.parser import MAX_PASSAGES_PER_DOC, MAX_UPLOAD_BYTES


def _assert_error(resp, status):
    assert resp.status_code == status, resp.text
    body = resp.json()
    assert isinstance(body, dict)
    assert isinstance(body.get("error"), str) and body["error"]


def _make_docx(paragraphs: list[tuple[str | None, str]], *, include_table: bool = False) -> bytes:
    body_parts = []
    for style, text in paragraphs:
        ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
        body_parts.append(f"<w:p>{ppr}<w:r><w:t>{text}</w:t></w:r></w:p>")
    if include_table:
        body_parts.append("<w:tbl><w:tr><w:tc><w:p><w:r><w:t>表单元格</w:t></w:r></w:p></w:tc></w:tr></w:tbl>")
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{''.join(body_parts)}</w:body>"
        "</w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", xml.encode("utf-8"))
    return buf.getvalue()


def _make_pdf_pages(
    pages: list[list[bytes]],
    *,
    compressed: bool = False,
    encrypted: bool = False,
) -> bytes:
    """Build a minimal valid PDF with explicit /Type /Pages -> /Type /Page -> /Contents tree."""
    if encrypted:
        return b"%PDF-1.7\n1 0 obj\n<< /Encrypt 2 0 R >>\nendobj\n%%EOF\n"
    objs: list[tuple[int, bytes]] = []
    next_id = 3
    page_ids: list[int] = []
    for page_streams in pages:
        page_id = next_id
        next_id += 1
        page_ids.append(page_id)
        stream_ids: list[int] = []
        for raw_stream in page_streams:
            sid = next_id
            next_id += 1
            stream_ids.append(sid)
            if compressed:
                payload = zlib.compress(raw_stream)
                objs.append(
                    (
                        sid,
                        b"<< /Filter /FlateDecode /Length "
                        + str(len(payload)).encode("ascii")
                        + b" >>\nstream\n"
                        + payload
                        + b"\nendstream",
                    )
                )
            else:
                objs.append(
                    (
                        sid,
                        b"<< /Length "
                        + str(len(raw_stream)).encode("ascii")
                        + b" >>\nstream\n"
                        + raw_stream
                        + b"\nendstream",
                    )
                )
        if len(stream_ids) == 1:
            contents = f"/Contents {stream_ids[0]} 0 R".encode("ascii")
        else:
            refs = " ".join(f"{sid} 0 R" for sid in stream_ids)
            contents = f"/Contents [{refs}]".encode("ascii")
        objs.append((page_id, b"<< /Type /Page /Parent 2 0 R " + contents + b" >>"))

    kids = " ".join(f"{pid} 0 R" for pid in page_ids).encode("ascii")
    all_objs = [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [" + kids + b"] /Count " + str(len(page_ids)).encode("ascii") + b" >>"),
        *objs,
    ]
    out = bytearray(b"%PDF-1.7\n")
    for oid, body in all_objs:
        out.extend(f"{oid} 0 obj\n".encode("ascii"))
        out.extend(body)
        out.extend(b"\nendobj\n")
    out.extend(b"trailer\n<< /Root 1 0 R >>\n%%EOF\n")
    return bytes(out)


def _pdf_utf16_stream(text: str) -> bytes:
    utf16_hex = ("feff" + text.encode("utf-16-be").hex()).encode("ascii")
    return b"BT /F1 12 Tf <" + utf16_hex + b"> Tj ET"


def test_upload_txt_and_markdown_pipeline(tmp_path, make_client):
    alice = make_client("up_txt", "password123")
    pid = alice.post("/api/workspace/projects", json={"title": "文本上传项目"}).json()["id"]

    md_bytes = "# 总则\n## 期限\n普通申请应在收到通知后7日内提交。\n\n## 术语\n核心流程称为【归档核验】。\n".encode("utf-8")
    res = alice.post(
        f"/api/workspace/projects/{pid}/documents?filename=../../notes.md",
        content=md_bytes,
        headers={"Content-Type": "text/markdown"},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    doc = body["document"]
    assert doc["filename"] == "notes.md"
    assert doc["parseStatus"] == "parsed"
    assert doc["passageCount"] == 2
    assert len(body["passages"]) == 2
    assert body["passages"][0]["chapterTitle"] == "总则 / 期限"
    assert body["passages"][0]["location"].endswith("第 3–3 行")

    # Long filename + long Markdown chapter still preserves exact line range suffix (<= 200 chars)
    long_name = ("很长的文件名称" * 15) + ".md"
    long_chap = "很长的章节路径" * 16
    long_md = f"# {long_chap}\n第一段正文内容。\n\n第二段正文内容。\n".encode("utf-8")
    r_long = alice.post(
        f"/api/workspace/projects/{pid}/documents?filename={long_name}",
        content=long_md,
    )
    assert r_long.status_code == 201, r_long.text
    loc1 = r_long.json()["passages"][0]["location"]
    loc2 = r_long.json()["passages"][1]["location"]
    assert len(loc1) <= 200 and loc1.endswith("第 2–2 行")
    assert len(loc2) <= 200 and loc2.endswith("第 4–4 行")
    assert loc1 != loc2

    # Truncated TXT (> MAX_PASSAGES_PER_DOC) is reported as needs_review, NEVER silently parsed
    many_paras = "\n\n".join(f"第{i}段合成内容。" for i in range(MAX_PASSAGES_PER_DOC + 5)).encode("utf-8")
    r_trunc = alice.post(
        f"/api/workspace/projects/{pid}/documents?filename=many.txt",
        content=many_paras,
    )
    assert r_trunc.status_code == 201, r_trunc.text
    assert r_trunc.json()["document"]["parseStatus"] == "needs_review"
    assert "截断" in r_trunc.json()["document"]["parseError"]
    assert r_trunc.json()["document"]["passageCount"] == MAX_PASSAGES_PER_DOC

    # Private blob stored strictly inside isolated upload dir under server-generated filename
    blobs = list((tmp_path / "uploads").rglob("*.bin"))
    assert len(blobs) == 3

    # Duplicate hash in same project returns 409 without leaving extra blob
    _assert_error(
        alice.post(
            f"/api/workspace/projects/{pid}/documents?filename=dup.md",
            content=md_bytes,
        ),
        409,
    )
    assert len(list((tmp_path / "uploads").rglob("*.bin"))) == 3

    # Feed parsed passage straight into P3-2 extract -> approve -> practice
    sid = body["passages"][0]["id"]
    qid = alice.post(f"/api/workspace/projects/{pid}/passages/{sid}/extract").json()["created"][0]["id"]
    assert alice.post(
        f"/api/workspace/projects/{pid}/questions/{qid}/transition",
        json={"action": "approve", "expectedVersion": 1},
    ).status_code == 200
    ans = alice.post(f"/api/projects/{pid}/questions/{qid}/answer", json={"answer": "7日"})
    assert ans.status_code == 200 and ans.json()["correct"] is True


def test_upload_docx_clean_and_table_isolation(make_client):
    alice = make_client("up_docx", "password123")
    pid = alice.post("/api/workspace/projects", json={"title": "DOCX 解析"}).json()["id"]

    clean_docx = _make_docx([("Heading1", "网络安全"), (None, "对称加密使用【相同密钥】加解密。")])
    r1 = alice.post(f"/api/workspace/projects/{pid}/documents?filename=clean.docx", content=clean_docx)
    assert r1.status_code == 201
    assert r1.json()["document"]["parseStatus"] == "parsed"
    assert r1.json()["passages"][0]["chapterTitle"] == "网络安全"
    assert r1.json()["passages"][0]["hasConflict"] is False

    table_docx = _make_docx([("Heading1", "参数表"), (None, "普通申请应在7日内完成。")], include_table=True)
    r2 = alice.post(f"/api/workspace/projects/{pid}/documents?filename=with_table.docx", content=table_docx)
    assert r2.status_code == 201
    assert r2.json()["document"]["parseStatus"] == "needs_review"
    assert "表格" in r2.json()["document"]["parseError"]
    assert r2.json()["passages"][0]["hasConflict"] is True


def test_upload_pdf_page_tree_encoding_and_validation_guards(make_client):
    alice = make_client("up_pdf", "password123")
    pid = alice.post("/api/workspace/projects", json={"title": "PDF 解析"}).json()["id"]

    # Page 1 is scanned (no text), Page 2 has TWO streams -> Page 2 MUST be cited as "第 2 页" (single merged page!)
    multi_page_pdf = _make_pdf_pages(
        [
            [b"q 1 0 0 1 cm Q"],
            [_pdf_utf16_stream("普通申请应在收到通知后"), _pdf_utf16_stream("7日内提交。")],
        ],
        compressed=True,
    )
    r_ok = alice.post(f"/api/workspace/projects/{pid}/documents?filename=rules.pdf", content=multi_page_pdf)
    assert r_ok.status_code == 201, r_ok.text
    assert r_ok.json()["document"]["parseStatus"] == "parsed"
    assert len(r_ok.json()["passages"]) == 1
    assert r_ok.json()["passages"][0]["location"].endswith("第 2 页")
    assert "7日" in r_ok.json()["passages"][0]["content"]

    # CID / BOM-less hex glyph codes (<00410042> with embedded NUL) MUST be isolated as needs_review (never persisted!)
    cid_pdf = _make_pdf_pages([[b"BT /F1 12 Tf <00410042> Tj ET"]])
    r_cid = alice.post(f"/api/workspace/projects/{pid}/documents?filename=cid.pdf", content=cid_pdf)
    assert r_cid.status_code == 201, r_cid.text
    assert r_cid.json()["document"]["parseStatus"] == "needs_review"
    assert "编码" in r_cid.json()["document"]["parseError"]
    assert r_cid.json()["passages"] == []

    # PDF without verifiable /Pages tree is isolated as needs_review
    no_tree_pdf = b"%PDF-1.7\n1 0 obj\n<< /Length 20 >>\nstream\nBT (Hello) Tj ET\nendstream\nendobj\n%%EOF\n"
    r_notree = alice.post(f"/api/workspace/projects/{pid}/documents?filename=notree.pdf", content=no_tree_pdf)
    assert r_notree.status_code == 201
    assert r_notree.json()["document"]["parseStatus"] == "needs_review"
    assert r_notree.json()["passages"] == []

    # Incremental PDF with obsolete /Pages tree MUST follow latest trailer /Root Catalog
    inc_pdf = (
        b"%PDF-1.7\n"
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>\nendobj\n"
        b"4 0 obj\n<< /Length 64 >>\nstream\n" + _pdf_utf16_stream("旧版废弃内容。") + b"\nendstream\nendobj\n"
        b"trailer\n<< /Root 1 0 R >>\n%%EOF\n"
        b"10 0 obj\n<< /Type /Catalog /Pages 11 0 R >>\nendobj\n"
        b"11 0 obj\n<< /Type /Pages /Kids [12 0 R] /Count 1 >>\nendobj\n"
        b"12 0 obj\n<< /Type /Page /Parent 11 0 R /Contents 13 0 R >>\nendobj\n"
        b"13 0 obj\n<< /Length 64 >>\nstream\n" + _pdf_utf16_stream("新版生效条款。") + b"\nendstream\nendobj\n"
        b"trailer\n<< /Root 10 0 R >>\n%%EOF\n"
    )
    r_inc = alice.post(f"/api/workspace/projects/{pid}/documents?filename=incremental.pdf", content=inc_pdf)
    assert r_inc.status_code == 201, r_inc.text
    assert r_inc.json()["document"]["parseStatus"] == "parsed"
    assert "新版生效条款" in r_inc.json()["passages"][0]["content"]
    assert "旧版废弃" not in r_inc.json()["passages"][0]["content"]

    # Broken content stream on page 2 MUST NOT yield partial "parsed" success
    broken_stream_pdf = (
        b"%PDF-1.7\n"
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >>\nendobj\n"
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>\nendobj\n"
        b"4 0 obj\n<< /Length 64 >>\nstream\n" + _pdf_utf16_stream("第一页正常文本。") + b"\nendstream\nendobj\n"
        b"5 0 obj\n<< /Type /Page /Parent 2 0 R /Contents 99 0 R >>\nendobj\n"
        b"trailer\n<< /Root 1 0 R >>\n%%EOF\n"
    )
    r_broken = alice.post(f"/api/workspace/projects/{pid}/documents?filename=broken_stream.pdf", content=broken_stream_pdf)
    assert r_broken.status_code == 201
    assert r_broken.json()["document"]["parseStatus"] == "needs_review"
    assert r_broken.json()["passages"] == []

    # Repeated compressed stream exceeding cumulative 10MB decompression budget is stopped & isolated
    big_chunk = zlib.compress(b" " * (2 * 1024 * 1024))
    refs_6x = b" ".join([b"4 0 R"] * 6)
    bomb_pdf = (
        b"%PDF-1.7\n"
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /Contents [" + refs_6x + b"] >>\nendobj\n"
        b"4 0 obj\n<< /Filter /FlateDecode /Length " + str(len(big_chunk)).encode("ascii") + b" >>\nstream\n"
        + big_chunk + b"\nendstream\nendobj\n"
        b"trailer\n<< /Root 1 0 R >>\n%%EOF\n"
    )
    r_bomb = alice.post(f"/api/workspace/projects/{pid}/documents?filename=bomb.pdf", content=bomb_pdf)
    assert r_bomb.status_code == 201
    assert r_bomb.json()["document"]["parseStatus"] == "needs_review"
    assert "上限" in r_bomb.json()["document"]["parseError"]

    # Deeply nested /Pages tree (>64 levels) does NOT raise RecursionError; isolated as needs_review
    deep_objs = [b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"]
    for i in range(2, 82):
        deep_objs.append(f"{i} 0 obj\n<< /Type /Pages /Kids [{i + 1} 0 R] /Count 1 >>\nendobj\n".encode("ascii"))
    deep_objs.append(b"82 0 obj\n<< /Type /Page /Parent 81 0 R >>\nendobj\n")
    deep_pdf = b"%PDF-1.7\n" + b"".join(deep_objs) + b"trailer\n<< /Root 1 0 R >>\n%%EOF\n"
    r_deep = alice.post(f"/api/workspace/projects/{pid}/documents?filename=deep.pdf", content=deep_pdf)
    assert r_deep.status_code == 201
    assert r_deep.json()["document"]["parseStatus"] == "needs_review"

    # Incremental PDF whose latest revision uses an XRef stream MUST NOT fall back to old trailer
    xref_inc_pdf = (
        inc_pdf
        + b"20 0 obj\n<< /Type /XRef /Root 10 0 R /Length 0 >>\nstream\n\nendstream\nendobj\n%%EOF\n"
    )
    r_xref = alice.post(f"/api/workspace/projects/{pid}/documents?filename=xref_inc.pdf", content=xref_inc_pdf)
    assert r_xref.status_code == 201
    assert r_xref.json()["document"]["parseStatus"] == "needs_review"

    # Valid whitespace inside single-filter FlateDecode array is accepted
    flate_body = zlib.compress(_pdf_utf16_stream("数组过滤器测试文本。"))
    ws_filter_pdf = (
        b"%PDF-1.7\n"
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>\nendobj\n"
        b"4 0 obj\n<< /Filter [\n  /FlateDecode\n] /Length "
        + str(len(flate_body)).encode("ascii")
        + b" >>\nstream\n"
        + flate_body
        + b"\nendstream\nendobj\n"
        b"trailer\n<< /Root 1 0 R >>\n%%EOF\n"
    )
    r_wsf = alice.post(f"/api/workspace/projects/{pid}/documents?filename=ws_filter.pdf", content=ws_filter_pdf)
    assert r_wsf.status_code == 201, r_wsf.text
    assert r_wsf.json()["document"]["parseStatus"] == "parsed"
    assert "数组过滤器测试文本" in r_wsf.json()["passages"][0]["content"]

    # Page text mentioning "/Type /XRef", nested trailer dict with hex string <AB>>> & decoy /Root, and "% endobj" comment
    tricky_stream = b"BT /F1 12 Tf (example /Type /XRef text) Tj ET"
    tricky_pdf = (
        b"%PDF-1.7\n"
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>\nendobj\n"
        b"4 0 obj\n<< /Length " + str(len(tricky_stream)).encode("ascii") + b" >>\nstream\n"
        + tricky_stream + b"\nendstream\nendobj\n"
        b"trailer\n<< /Custom << /Key <AB>>> /Note (example trailer text) /Other << /Root 99 0 R >> /Root 1 0 R >>\n% trailer endobj\n%%EOF\n"
    )
    r_tricky = alice.post(f"/api/workspace/projects/{pid}/documents?filename=tricky.pdf", content=tricky_pdf)
    assert r_tricky.status_code == 201, r_tricky.text
    assert r_tricky.json()["document"]["parseStatus"] == "parsed"
    assert "example /Type /XRef text" in r_tricky.json()["passages"][0]["content"]

    # Truncated final trailer MUST be rejected as needs_review instead of falling back to an earlier trailer
    trunc_trailer_pdf = tricky_pdf + b"xref\n0 1\n0000000000 65535 f \ntrailer\n%%EOF\n"
    r_trunc_tr = alice.post(
        f"/api/workspace/projects/{pid}/documents?filename=trunc_trailer.pdf", content=trunc_trailer_pdf
    )
    assert r_trunc_tr.status_code == 201
    assert r_trunc_tr.json()["document"]["parseStatus"] == "needs_review"

    # Encrypted PDF isolated as failed
    enc_pdf = _make_pdf_pages([], encrypted=True)
    r_enc = alice.post(f"/api/workspace/projects/{pid}/documents?filename=locked.pdf", content=enc_pdf)
    assert r_enc.status_code == 201
    assert r_enc.json()["document"]["parseStatus"] == "failed"
    assert "加密" in r_enc.json()["document"]["parseError"]
    assert r_enc.json()["passages"] == []

    # Scanned / image-only PDF isolated as needs_review
    scan_pdf = _make_pdf_pages([[b"q 1 0 0 1 cm Q"]])
    r_scan = alice.post(f"/api/workspace/projects/{pid}/documents?filename=scan.pdf", content=scan_pdf)
    assert r_scan.status_code == 201
    assert r_scan.json()["document"]["parseStatus"] == "needs_review"
    assert r_scan.json()["passages"] == []

    # Unsupported extension, empty body, and >5MB upload rejected
    _assert_error(alice.post(f"/api/workspace/projects/{pid}/documents?filename=bad.exe", content=b"abc"), 400)
    _assert_error(alice.post(f"/api/workspace/projects/{pid}/documents?filename=empty.txt", content=b""), 400)
    _assert_error(
        alice.post(f"/api/workspace/projects/{pid}/documents?filename=huge.txt", content=b"a" * (MAX_UPLOAD_BYTES + 1)),
        413,
    )


def test_replace_prevents_reactivation_and_delete_cleans_up(engine, tmp_path, make_client):
    alice = make_client("up_alice", "password123")
    bob = make_client("up_bob", "password123")
    pid = alice.post("/api/workspace/projects", json={"title": "换版与删除"}).json()["id"]

    v1 = alice.post(
        f"/api/workspace/projects/{pid}/documents?filename=guide.txt",
        content="普通申请应在收到通知后7日内提交。".encode("utf-8"),
    ).json()
    doc_id = v1["document"]["id"]
    sid = v1["passages"][0]["id"]
    qid = alice.post(f"/api/workspace/projects/{pid}/passages/{sid}/extract").json()["created"][0]["id"]
    assert alice.post(
        f"/api/workspace/projects/{pid}/questions/{qid}/transition",
        json={"action": "approve", "expectedVersion": 1},
    ).status_code == 200
    assert alice.post(f"/api/projects/{pid}/questions/{qid}/answer", json={"answer": "7日"}).status_code == 200

    # Cross-user upload / replace / delete all return 404
    _assert_error(bob.post(f"/api/workspace/projects/{pid}/documents?filename=x.txt", content=b"hello"), 404)
    _assert_error(bob.put(f"/api/workspace/projects/{pid}/documents/{doc_id}/replace?filename=x.txt", content=b"hello"), 404)
    _assert_error(bob.delete(f"/api/workspace/projects/{pid}/documents/{doc_id}"), 404)

    # Replace v1 -> v2 isolates old passage, suspends old approved question, replaces blob on disk
    rep = alice.put(
        f"/api/workspace/projects/{pid}/documents/{doc_id}/replace?filename=guide_v2.txt",
        content="普通申请应在收到通知后10日内提交。".encode("utf-8"),
    )
    assert rep.status_code == 200, rep.text
    assert rep.json()["document"]["version"] == 2
    assert rep.json()["suspendedCount"] == 1
    assert alice.get(f"/api/projects/{pid}").json()["questions"] == []
    blobs_after_replace = list((tmp_path / "uploads").rglob("*.bin"))
    assert len(blobs_after_replace) == 1
    assert f"{doc_id}_v2.bin" == blobs_after_replace[0].name

    # Superseded v1 passage CANNOT clear conflict, CANNOT extract, CANNOT create/revise/reopen/approve!
    _assert_error(
        alice.put(f"/api/workspace/projects/{pid}/passages/{sid}/conflict", json={"hasConflict": False}),
        400,
    )
    _assert_error(alice.post(f"/api/workspace/projects/{pid}/passages/{sid}/extract"), 400)
    _assert_error(
        alice.post(
            f"/api/workspace/projects/{pid}/questions",
            json={"passageId": sid, "keypointTitle": "旧版尝试", "startOffset": 11, "endOffset": 13},
        ),
        400,
    )
    _assert_error(
        alice.patch(f"/api/workspace/projects/{pid}/questions/{qid}", json={"keypointTitle": "修订旧版"}),
        400,
    )
    _assert_error(
        alice.post(
            f"/api/workspace/projects/{pid}/questions/{qid}/transition",
            json={"action": "reopen", "expectedVersion": 1},
        ),
        400,
    )

    # Delete document cascades passages/questions, cleans user_progress AND removes blob from disk
    deleted = alice.delete(f"/api/workspace/projects/{pid}/documents/{doc_id}")
    assert deleted.status_code == 200 and deleted.json()["removedQuestions"] == 1
    assert list((tmp_path / "uploads").rglob("*.bin")) == []
    with engine.connect() as conn:
        assert conn.execute(sa.select(user_progress).where(user_progress.c.project_stable_id == pid)).fetchall() == []


def test_migration_004_downgrade_and_reupgrade(engine, make_client):
    config = Config()
    config.set_main_option("script_location", str(ROOT / "migrations").replace("%", "%%"))
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "003")
    upgrade(engine)
    alice = make_client("after_004", "password123")
    pid = alice.post("/api/workspace/projects", json={"title": "004复验"}).json()["id"]
    resp = alice.post(f"/api/workspace/projects/{pid}/documents?filename=ok.txt", content="合成段落内容。".encode("utf-8"))
    assert resp.status_code == 201
