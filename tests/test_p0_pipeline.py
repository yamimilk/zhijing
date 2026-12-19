import io
import json
import threading
import time

import pytest

from apps.api import llm
from apps.api.parser import parse_document


def test_scanned_pdf_local_ocr():
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (900, 240), "white")
    ImageDraw.Draw(image).text((70, 60), "TEST 12345", font=ImageFont.load_default(size=96), fill="black")
    stream = io.BytesIO()
    image.save(stream, format="PDF")
    result = parse_document("scan.pdf", ".pdf", stream.getvalue())
    assert result["status"] == "needs_review"
    assert "12345" in result["passages"][0]["content"]
    assert "第 1 页" in result["passages"][0]["location"]


def setup(client, text="普通申请应在收到通知后7日内提交，核心机制称为【双阶段提交】。"):
    pid = client.post("/api/workspace/projects", json={"title": "验收"}).json()["id"]
    path = f"/api/workspace/projects/{pid}"
    sid = client.post(path + "/passages", json=dict(chapterTitle="章节", location="第1页", content=text)).json()["id"]
    return pid, path, sid


@pytest.mark.parametrize("kind", ["cloze", "single", "multi", "judge", "short", "card"])
def test_answer(client, kind):
    pid, path, sid = setup(client)
    q = client.post(path + f"/passages/{sid}/extract").json()["created"][0]
    key = q["id"]
    assert client.post(path + "/learning/format", json=dict(id=key, kind=kind)).status_code == 200
    assert client.post(path + f"/questions/{key}/transition", json=dict(action="approve")).status_code == 200
    practice = f"/api/projects/{pid}"
    row = client.get(practice).json()["questions"][0]
    assert row["kind"] == kind and "answer" not in row and "source" not in row

    def submit(value):
        return client.post(practice + f"/questions/{key}/answer", json=dict(answer=value)).json()

    if kind == "card":
        assert submit("__flip__")["answer"] == q["answer"]
        assert not client.get(practice).json()["questions"][0]["done"]
    answer = q["answer"]
    if kind == "single":
        assert answer in row["options"]
    if kind == "multi":
        answer = json.dumps(sorted(set(answer)))
    if kind == "judge":
        answer = "是" if answer == row["proposal"] else "否"
    if kind == "card":
        answer = "__known__"
    assert not submit("")["correct"]
    assert submit(answer)["correct"]


def test_cancel_resume_review_gate(client, monkeypatch):
    _, path, sid = setup(client)
    for prefix, model in [("LLM", "writer"), ("REVIEW", "checker")]:
        monkeypatch.setenv(f"ZHIJING_{prefix}_MODEL", model)
        monkeypatch.setenv(f"ZHIJING_{prefix}_BASE_URL", "http://localhost:12345")
    gate, started = threading.Event(), threading.Event()

    def suggest(cfg, text):
        started.set()
        gate.wait(3)
        return [dict(answer="7日", contextBefore="后", keypointTitle="期限", reason="数字")]

    monkeypatch.setattr(llm, "suggest", suggest)
    panel = path + "/learning"
    def action(op, **data):
        resp = client.post(panel + "/" + op, json=dict(confirmedHost="localhost:12345", **data))
        assert resp.status_code == 200, resp.text
        return resp.json()["jobs"][0]

    def finish(expected):
        for _ in range(120):
            job = client.get(panel).json()["jobs"][0]
            if job["status"] not in ("running", "queued"):
                assert job["status"] == expected, job
                return
            time.sleep(0.05)
        pytest.fail("timeout")

    job = action("start", kind="generate")
    assert started.wait(3)
    action("cancel", id=job["id"])
    gate.set()
    finish("cancelled")
    # Allow the cancelled request to return before retrying.
    from apps.api.llm import _active
    for _ in range(100):
        if not _active:
            break
        time.sleep(.02)
    assert not client.get(path).json()["questions"]
    action("retry", id=job["id"])
    finish("completed")
    q = client.get(path).json()["questions"][0]
    def approve():
        return client.post(path + "/questions/" + q["id"] + "/transition", json=dict(action="approve"))
    assert approve().status_code == 400
    for passed in (False, True):
        monkeypatch.setattr(llm, "complete", lambda *_: dict(passed=passed, reason="合成检查"))
        action("start", kind="review")
        finish("completed")
        assert approve().status_code == (200 if passed else 400)
    action("start", kind="generate")
    finish("completed")
    assert len(client.get(path).json()["questions"]) == 1


def test_conflict_withdraws_existing_question_and_coverage(client):
    pid, path, sid = setup(client, "普通申请应在收到通知后7日内提交。")
    q = client.post(path + f"/passages/{sid}/extract").json()["created"][0]
    approve = path + "/questions/" + q["id"] + "/transition"
    assert client.post(approve, json=dict(action="approve")).status_code == 200
    scan = path + "/learning/scan"
    assert client.post(scan, json={}).json()["coverage"]["covered"] == 1
    practice = f"/api/projects/{pid}"
    assert client.get(practice).json()["questions"]
    client.post(path + "/passages", json=dict(chapterTitle="追加", location="第2页",
                content="普通申请应在收到通知后9日内提交。"))
    assert not client.get(practice).json()["questions"]
    data = client.post(scan, json={}).json()
    assert data["coverage"]["covered"] == 0
    client.post(path + "/learning/resolve", json=dict(id=data["conflicts"][0]["id"]))
    assert client.get(practice).json()["questions"]


def test_negation_and_exception():
    from types import SimpleNamespace
    from apps.api.learning import conflicts
    from unittest.mock import Mock
    c = Mock()
    c.execute.return_value.scalar.return_value = []
    for a, b in [("资料可以转发", "资料不可转发"), ("资料可以转发", "资料可以转发，但内部文件除外")]:
        assert conflicts(c, "p", {i: SimpleNamespace(id=i, content=t, document_id=i, location=i)
                                 for i, t in enumerate([a, b], 1)})


def test_large_upload_and_text_pdf(client):
    _, path, _ = setup(client)
    result = client.post(path + "/documents?filename=big.txt", content=b"a" * (6*1024**2))
    assert result.status_code == 201
    chunks = [b"<< /Type /Catalog /Pages 2 0 R >>",
              b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
              b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /Contents 4 0 R "
              b"/Resources << /Font << /F1 5 0 R >> >> >>",
              b"<< /Length 38 >>\nstream\nBT /F1 12 Tf 20 70 Td (Alpha) Tj ET\nendstream",
              b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    data = b"%PDF-1.7\n"
    refs = b"xref\n0 6\n0000000000 65535 f \n"
    for i, chunk in enumerate(chunks, 1):
        refs += f"{len(data):010} 00000 n \n".encode()
        data += f"{i} 0 obj\n".encode() + chunk + b"\nendobj\n"
    data += refs + b"trailer\n<< /Root 1 0 R /Size 6 >>\nstartxref\n%d\n%%%%EOF" % len(data)
    pdf = parse_document("file.pdf", ".pdf", data)
    assert pdf["status"] == "parsed"
    assert pdf["passages"][0]["content"] == "Alpha"
