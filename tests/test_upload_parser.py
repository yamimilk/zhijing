import io
from pathlib import Path
import zipfile
import zlib

from alembic import command
from alembic.config import Config
import sqlalchemy as sa

from apps.api.database import ROOT, upgrade, user_progress
from apps.api.parser import MAX_UPLOAD_BYTES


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


def _make_pdf(text: str | None = None, *, compressed: bool = False, encrypted: bool = False) -> bytes:
    if encrypted:
        return b"%PDF-1.7\n1 0 obj\n<< /Encrypt 2 0 R >>\nendobj\n%%EOF\n"
    if text is None:
        return b"%PDF-1.7\n1 0 obj\n<< /Length 12 >>\nstream\nq 1 0 0 1 cm Q\nendstream\nendobj\n%%EOF\n"
    utf16_hex = ("feff" + text.encode("utf-16-be").hex()).encode("ascii")
    raw_stream = b"BT /F1 12 Tf <" + utf16_hex + b"> Tj ET"
    if compressed:
        payload = zlib.compress(raw_stream)
        return (
            b"%PDF-1.7\n1 0 obj\n<< /Filter /FlateDecode /Length "
            + str(len(payload)).encode("ascii")
            + b" >>\nstream\n"
            + payload
            + b"\nendstream\nendobj\n%%EOF\n"
        )
    return (
        b"%PDF-1.7\n1 0 obj\n<< /Length "
        + str(len(raw_stream)).encode("ascii")
        + b" >>\nstream\n"
        + raw_stream
        + b"\nendstream\nendobj\n%%EOF\n"
    )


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
    assert "第 3–3 行" in body["passages"][0]["location"]

    # Private blob stored strictly inside isolated upload dir under server-generated filename
    blobs = list((tmp_path / "uploads").rglob("*.bin"))
    assert len(blobs) == 1
    assert blobs[0].read_bytes() == md_bytes

    # Duplicate hash in same project returns 409 without leaving extra blob
    _assert_error(
        alice.post(
            f"/api/workspace/projects/{pid}/documents?filename=dup.md",
            content=md_bytes,
        ),
        409,
    )
    assert len(list((tmp_path / "uploads").rglob("*.bin"))) == 1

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
    # Risky passage is auto-marked conflicted so publish gate blocks unverified publishing
    assert r2.json()["passages"][0]["hasConflict"] is True


def test_upload_pdf_and_validation_guards(make_client):
    alice = make_client("up_pdf", "password123")
    pid = alice.post("/api/workspace/projects", json={"title": "PDF 解析"}).json()["id"]

    # FlateDecode PDF with UTF-16BE Chinese text
    ok_pdf = _make_pdf("普通申请应在收到通知后7日内提交。", compressed=True)
    r_ok = alice.post(f"/api/workspace/projects/{pid}/documents?filename=rules.pdf", content=ok_pdf)
    assert r_ok.status_code == 201
    assert r_ok.json()["document"]["parseStatus"] == "parsed"
    assert "7日" in r_ok.json()["passages"][0]["content"]
    assert "第 1 页" in r_ok.json()["passages"][0]["location"]

    # Encrypted PDF isolated as failed
    enc_pdf = _make_pdf(encrypted=True)
    r_enc = alice.post(f"/api/workspace/projects/{pid}/documents?filename=locked.pdf", content=enc_pdf)
    assert r_enc.status_code == 201
    assert r_enc.json()["document"]["parseStatus"] == "failed"
    assert "加密" in r_enc.json()["document"]["parseError"]
    assert r_enc.json()["passages"] == []

    # Scanned / image-only PDF isolated as needs_review
    scan_pdf = _make_pdf(None)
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


def test_replace_and_delete_document_lifecycle_and_isolation(engine, tmp_path, make_client):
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
