import contextlib
import json
import logging
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from apps.api.main import create_app
from apps.api.database import review_questions, review_audit_logs


LLM_BASE_URL = "ZHIJING_LLM_BASE_URL"
LLM_MODEL = "ZHIJING_LLM_MODEL"
LLM_API_KEY = "ZHIJING_LLM_API_KEY"
LLM_TIMEOUT = "ZHIJING_LLM_TIMEOUT"
LLM_ENV_KEYS = (LLM_BASE_URL, LLM_MODEL, LLM_API_KEY, LLM_TIMEOUT)

SYNTH_KEY = "sk-synthetic-llm-key-DO-NOT-LEAK-9f3a"
SYNTH_MODEL = "synthetic-p4-model"
SYNTH_URL_TOKEN = "synthetic-query-token-DO-NOT-LEAK"


def _assistant_content(candidates):
    return json.dumps({"candidates": candidates}, ensure_ascii=False)


def _candidate(answer, *, context_before="", keypoint_title="合成考点", reason="合成理由"):
    return {
        "answer": answer,
        "contextBefore": context_before,
        "keypointTitle": keypoint_title,
        "reason": reason,
    }


class _QuietThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        return


class _FakeLLMHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        return

    def do_POST(self):
        self.server.fake._handle_request(self, "POST")

    def do_GET(self):
        self.server.fake._handle_request(self, "GET")


class FakeLLM:
    """Local OpenAI-compatible fake model served over real HTTP."""

    def __init__(self):
        self._lock = threading.Lock()
        self.requests = []
        self._behaviors = []
        self.block_event = threading.Event()
        self.release_event = threading.Event()
        self._server = None
        self._thread = None

    @property
    def port(self):
        return self._server.server_address[1]

    @property
    def host(self):
        return f"127.0.0.1:{self.port}"

    @property
    def calls(self):
        with self._lock:
            return len(self.requests)

    def enqueue(self, **behavior):
        with self._lock:
            self._behaviors.append(dict(behavior))

    def arm_block(self):
        self.block_event.clear()
        self.release_event.clear()

    def wait_blocked(self, timeout=5):
        return self.block_event.wait(timeout)

    def release(self):
        self.release_event.set()

    def _handle_request(self, handler, method):
        length = int(handler.headers.get("Content-Length") or 0)
        raw_body = handler.rfile.read(length) if length else b""
        text_body = raw_body.decode("utf-8", "replace")
        parsed = None
        if text_body:
            try:
                parsed = json.loads(text_body)
            except Exception:
                parsed = None
        with self._lock:
            self.requests.append(
                {
                    "method": method,
                    "path": handler.path,
                    "headers": {k.lower(): v for k, v in handler.headers.items()},
                    "body": text_body,
                    "json": parsed,
                }
            )
            behavior = (
                self._behaviors.pop(0)
                if self._behaviors
                else {"content": _assistant_content([])}
            )

        if behavior.get("block"):
            self.block_event.set()
            self.release_event.wait(timeout=10)

        status = int(behavior.get("status", 200))
        headers = dict(behavior.get("headers") or {})
        if "raw" in behavior:
            body = behavior["raw"]
            if isinstance(body, str):
                body = body.encode("utf-8")
            headers.setdefault(
                "Content-Type", behavior.get("content_type", "text/plain; charset=utf-8")
            )
        elif "content" in behavior:
            payload = {
                "id": "chatcmpl-fake",
                "object": "chat.completion",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": behavior["content"]},
                        "finish_reason": "stop",
                    }
                ],
            }
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers.setdefault("Content-Type", "application/json; charset=utf-8")
        else:
            body = b""
            headers.setdefault("Content-Type", "application/json; charset=utf-8")

        try:
            handler.send_response(status)
            for key, value in headers.items():
                handler.send_header(key, value)
            handler.send_header("Content-Length", str(len(body)))
            handler.end_headers()
            if body:
                handler.wfile.write(body)
                handler.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            return

    def __enter__(self):
        self._server = _QuietThreadingHTTPServer(("127.0.0.1", 0), _FakeLLMHandler)
        self._server.fake = self
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.release_event.set()
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)
        return False


def _clear_llm_env(monkeypatch):
    for name in LLM_ENV_KEYS:
        monkeypatch.delenv(name, raising=False)


def _configure_fake(
    monkeypatch,
    fake,
    *,
    key=SYNTH_KEY,
    model=SYNTH_MODEL,
    timeout="10",
    path="/v1",
):
    monkeypatch.setenv(LLM_BASE_URL, f"http://127.0.0.1:{fake.port}{path}")
    monkeypatch.setenv(LLM_MODEL, model)
    if key is None:
        monkeypatch.delenv(LLM_API_KEY, raising=False)
    else:
        monkeypatch.setenv(LLM_API_KEY, key)
    if timeout is None:
        monkeypatch.delenv(LLM_TIMEOUT, raising=False)
    else:
        monkeypatch.setenv(LLM_TIMEOUT, str(timeout))
    return fake.host


@contextlib.contextmanager
def _clients(engine):
    app = create_app(engine)
    sessions = []

    def make(username=None, password="password123", display_name=None):
        session = TestClient(app)
        session.__enter__()
        sessions.append(session)
        if username is not None:
            payload = {"username": username, "password": password}
            if display_name is not None:
                payload["displayName"] = display_name
            resp = session.post("/api/auth/register", json=payload)
            assert resp.status_code == 201, resp.text
        return session

    try:
        yield make
    finally:
        for session in reversed(sessions):
            session.__exit__(None, None, None)


def _login(client, username, password="password123"):
    resp = client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return resp


def _assert_error(resp, status):
    assert resp.status_code == status, resp.text
    body = resp.json()
    assert isinstance(body, dict)
    assert isinstance(body.get("error"), str) and body["error"]


def _assert_generic_cjk_error(resp, status):
    _assert_error(resp, status)
    assert re.search(r"[\u4e00-\u9fff]", resp.json()["error"]), resp.text


def _setup_passage(client, content, *, title="合成项目", chapter="合成章节"):
    project = client.post("/api/workspace/projects", json={"title": title})
    assert project.status_code == 201, project.text
    pid = project.json()["id"]
    passage = client.post(
        f"/api/workspace/projects/{pid}/passages",
        json={"chapterTitle": chapter, "content": content},
    )
    assert passage.status_code in (200, 201), passage.text
    return pid, passage.json()["id"]


def _generate_url(pid, sid):
    return f"/api/workspace/projects/{pid}/passages/{sid}/generate"


def _generate(client, pid, sid, confirmed_host):
    return client.post(_generate_url(pid, sid), json={"confirmedHost": confirmed_host})


def _post_in_thread(client, url, payload):
    result = {}

    def run():
        try:
            result["resp"] = client.post(url, json=payload)
        except BaseException as exc:  # pragma: no cover - surfaced in main thread
            result["exc"] = exc

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, result


def _collect_thread_response(thread, result, fake):
    thread.join(timeout=8)
    if thread.is_alive():
        fake.release()
        thread.join(timeout=2)
        pytest.fail("生成请求在预期时间内未返回")
    if "exc" in result:
        raise result["exc"]
    return result["resp"]


def _audit_entries(engine, action):
    with engine.connect() as conn:
        stmt = sa.select(review_audit_logs).where(review_audit_logs.c.action == action)
        return [dict(row) for row in conn.execute(stmt).mappings()]


def _rows_with_answer(engine, answer):
    with engine.connect() as conn:
        stmt = sa.select(review_questions).where(review_questions.c.answer_text == answer)
        return [dict(row) for row in conn.execute(stmt).mappings()]


def _all_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _all_strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _all_strings(item)


def test_status_contract_redacts_host_and_requires_login(engine, monkeypatch):
    with FakeLLM() as fake:
        # Default config: remote https without API key is not configured.
        _clear_llm_env(monkeypatch)
        with _clients(engine) as make:
            anon = make()
            _assert_error(anon.get("/api/workspace/llm/status"), 401)

            alice = make("llm_status_default", "password123", "状态默认")
            resp = alice.get("/api/workspace/llm/status")
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["configured"] is False
            assert isinstance(body["model"], str) and body["model"]
            assert isinstance(body["host"], str)
            assert isinstance(body["reason"], str) and body["reason"]
            assert "/" not in body["host"]

        # Loopback is configured even without a key; host strips path and query.
        monkeypatch.setenv(
            LLM_BASE_URL,
            f"http://127.0.0.1:{fake.port}/v1/secret-path?token={SYNTH_URL_TOKEN}#frag",
        )
        monkeypatch.setenv(LLM_MODEL, "synthetic-local-model")
        monkeypatch.delenv(LLM_API_KEY, raising=False)
        monkeypatch.delenv(LLM_TIMEOUT, raising=False)
        with _clients(engine) as make:
            alice = make("llm_status_local", "password123", "状态本机")
            resp = alice.get("/api/workspace/llm/status")
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["configured"] is True
            assert body["model"] == "synthetic-local-model"
            assert body["host"] == fake.host
            assert body["reason"] is None
            assert "secret-path" not in resp.text
            assert SYNTH_URL_TOKEN not in resp.text

        # Remote https with key is configured; host has no path/query/key.
        monkeypatch.setenv(
            LLM_BASE_URL,
            "https://llm.example.test:8443/v1/secret-path?token=secret#frag",
        )
        monkeypatch.setenv(LLM_MODEL, "remote-synthetic-model")
        monkeypatch.setenv(LLM_API_KEY, SYNTH_KEY)
        with _clients(engine) as make:
            alice = make("llm_status_https", "password123", "状态远端")
            resp = alice.get("/api/workspace/llm/status")
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["configured"] is True
            assert body["model"] == "remote-synthetic-model"
            assert body["host"] == "llm.example.test:8443"
            assert body["reason"] is None
            assert SYNTH_KEY not in resp.text
            assert "secret-path" not in resp.text

        # Remote plaintext HTTP is treated as unconfigured even with an API key.
        monkeypatch.setenv(LLM_BASE_URL, "http://llm.example.test/v1")
        monkeypatch.setenv(LLM_MODEL, SYNTH_MODEL)
        monkeypatch.setenv(LLM_API_KEY, SYNTH_KEY)
        with _clients(engine) as make:
            alice = make("llm_status_plain", "password123", "状态明文")
            resp = alice.get("/api/workspace/llm/status")
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["configured"] is False
            assert isinstance(body["reason"], str) and body["reason"]
            assert "https" in body["reason"].lower() or "明文" in body["reason"]
            assert SYNTH_KEY not in resp.text


def test_generate_success_uses_real_http_chat_completions_and_audits(engine, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    with FakeLLM() as fake:
        host = _configure_fake(monkeypatch, fake)
        content = "普通申请应在收到通知后7日内提交，核心机制称为双阶段提交。"
        candidates = [
            _candidate("7日", context_before="普通申请应在收到通知后", keypoint_title="申请期限"),
            _candidate("双阶段提交", keypoint_title="核心机制"),
        ]
        fake.enqueue(content=_assistant_content(candidates))
        with _clients(engine) as make:
            alice = make("llm_success", "password123", "生成成功")
            pid, sid = _setup_passage(alice, content)
            caplog.clear()
            resp = _generate(alice, pid, sid, host)
            assert resp.status_code == 200, resp.text
            assert fake.calls == 1
            request = fake.requests[0]
            assert request["method"] == "POST"
            assert request["path"].split("?", 1)[0].endswith("/chat/completions")
            assert isinstance(request["json"], dict)
            assert request["json"]["model"] == SYNTH_MODEL
            assert content in json.dumps(request["json"], ensure_ascii=False)
            assert request["headers"].get("authorization") == f"Bearer {SYNTH_KEY}"

            body = resp.json()
            assert body["model"] == SYNTH_MODEL
            assert body["skipped"] == 0
            assert body["rejected"] == []
            assert body["gapReason"] is None
            created = body["created"]
            assert len(created) == 2
            assert {item["answer"] for item in created} == {"7日", "双阶段提交"}
            for item in created:
                assert item["before"] + item["answer"] + item["after"] == content
                assert item["status"] == "pending_review"
                assert item["publishable"] is False
                assert item["verdict"]["passed"] is False
                assert alice.post(f"/api/workspace/projects/{pid}/questions/{item['id']}/transition",
                                  json={"action": "approve"}).status_code == 400
                assert item["keypointTitle"]
            assert SYNTH_KEY not in resp.text
            assert SYNTH_KEY not in caplog.text

            audits = _audit_entries(engine, "extract_llm")
            assert audits, "successful generation must write extract_llm audit entries"
            assert all(row.get("action") == "extract_llm" for row in audits)
            model_mentions = [
                value
                for row in audits
                for value in _all_strings(row)
                if SYNTH_MODEL in value
            ]
            assert model_mentions, "extract_llm audit must record the model name"
            assert any(len(value) <= 500 for value in model_mentions)
            rows = _rows_with_answer(engine, "7日")
            assert len(rows) == 1
            _ = alice


def test_candidate_validation_hallucination_and_all_rejected_gap_reason(engine, monkeypatch):
    with FakeLLM() as fake:
        host = _configure_fake(monkeypatch, fake)
        content = "普通申请应在收到通知后7日内提交。"
        candidates = [
            _candidate("7日", keypoint_title="期限"),
            {"answer": 123, "contextBefore": "", "keypointTitle": "类型错误", "reason": "非字符串"},
            {"answer": "", "contextBefore": "", "keypointTitle": "空答案", "reason": "空串"},
            {"contextBefore": "", "keypointTitle": "缺失答案", "reason": "缺字段"},
            "not-an-object",
            _candidate("原文中不存在的答案", keypoint_title="幻觉"),
        ]
        fake.enqueue(content=_assistant_content(candidates))
        with _clients(engine) as make:
            alice = make("llm_candidates", "password123", "候选校验")
            pid, sid = _setup_passage(alice, content)
            resp = _generate(alice, pid, sid, host)
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert [item["answer"] for item in body["created"]] == ["7日"]
            assert body["skipped"] == 0
            assert len(body["rejected"]) == 5
            for item in body["rejected"]:
                assert isinstance(item.get("answer"), str)
                assert isinstance(item.get("reason"), str) and item["reason"]
            hallucinated = [
                item for item in body["rejected"] if item["answer"] == "原文中不存在的答案"
            ]
            assert len(hallucinated) == 1
            assert "找不到" in hallucinated[0]["reason"]
            assert body["gapReason"] is None

            # All candidates rejected -> created empty with explicit gapReason.
            fake.enqueue(content=_assistant_content([_candidate("完全不存在于原文")]))
            resp2 = _generate(alice, pid, sid, host)
            assert resp2.status_code == 200, resp2.text
            body2 = resp2.json()
            assert body2["created"] == []
            assert body2["skipped"] == 0
            assert len(body2["rejected"]) == 1
            assert isinstance(body2["gapReason"], str)
            assert "停止出题" in body2["gapReason"]


def test_multiple_occurrence_disambiguation_and_overlapping_search(engine, monkeypatch):
    with FakeLLM() as fake:
        host = _configure_fake(monkeypatch, fake)
        content = "普通申请应在收到通知后7日内提交；特殊申请应在收到通知后7日内提交。"
        candidates = [
            _candidate("7日", context_before="普通申请应在收到通知后", keypoint_title="普通期限"),
            _candidate("7日", context_before="", keypoint_title="歧义期限"),
            _candidate("7日", context_before="特殊申请应在收到通知后", keypoint_title="特殊期限"),
        ]
        fake.enqueue(content=_assistant_content(candidates))
        with _clients(engine) as make:
            alice = make("llm_occurrences", "password123", "多次出现")
            pid, sid = _setup_passage(alice, content)
            resp = _generate(alice, pid, sid, host)
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["skipped"] == 0
            assert len(body["created"]) == 2
            assert len(body["rejected"]) == 1
            assert "无法唯一定位" in body["rejected"][0]["reason"]
            befores = [item["before"] for item in body["created"]]
            assert any(before.endswith("普通申请应在收到通知后") for before in befores)
            assert any(before.endswith("特殊申请应在收到通知后") for before in befores)
            for item in body["created"]:
                assert item["before"] + item["answer"] + item["after"] == content

            # Occurrence counting must include overlapping matches: "甲甲" occurs twice in "甲甲甲".
            fake.enqueue(
                content=_assistant_content(
                    [_candidate("甲甲", keypoint_title="重叠查找")]
                )
            )
            pid2, sid2 = _setup_passage(alice, "甲甲甲")
            resp2 = _generate(alice, pid2, sid2, host)
            assert resp2.status_code == 200, resp2.text
            body2 = resp2.json()
            assert body2["created"] == []
            assert len(body2["rejected"]) == 1
            assert "无法唯一定位" in body2["rejected"][0]["reason"]


def test_evidence_gate_rejects_whitespace_and_insufficient_context(engine, monkeypatch):
    with FakeLLM() as fake:
        host = _configure_fake(monkeypatch, fake)
        fake.enqueue(
            content=_assistant_content([_candidate(" A ", keypoint_title="首尾空白")])
        )
        with _clients(engine) as make:
            alice = make("llm_gate", "password123", "证据门禁")
            pid, sid = _setup_passage(alice, "示例文本 A B 结束文本。")
            resp = _generate(alice, pid, sid, host)
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["created"] == []
            assert len(body["rejected"]) == 1
            assert body["rejected"][0]["answer"] == " A "
            assert body["rejected"][0]["reason"]
            assert isinstance(body["gapReason"], str)
            assert "停止出题" in body["gapReason"]

            content = "普通申请应在收到通知后7日内提交。"
            fake.enqueue(
                content=_assistant_content([_candidate(content, keypoint_title="上下文不足")])
            )
            pid2, sid2 = _setup_passage(alice, content)
            resp2 = _generate(alice, pid2, sid2, host)
            assert resp2.status_code == 200, resp2.text
            body2 = resp2.json()
            assert body2["created"] == []
            assert len(body2["rejected"]) == 1
            assert body2["rejected"][0]["answer"] == content
            assert body2["rejected"][0]["reason"]
            assert isinstance(body2["gapReason"], str)
            assert "停止出题" in body2["gapReason"]


def test_duplicate_ranges_skip_but_partial_overlap_is_allowed(engine, monkeypatch):
    with FakeLLM() as fake:
        host = _configure_fake(monkeypatch, fake)
        content = "普通申请应在收到通知后7日内提交，核心机制称为双阶段提交。"
        fake.enqueue(
            content=_assistant_content(
                [
                    _candidate("7日", keypoint_title="已有区间"),
                    _candidate("双阶段提交", keypoint_title="新考点"),
                    _candidate("双阶段提交", keypoint_title="本批重复"),
                    _candidate("7日内", keypoint_title="部分重叠"),
                ]
            )
        )
        with _clients(engine) as make:
            alice = make("llm_duplicates", "password123", "重复区间")
            pid, sid = _setup_passage(alice, content)
            start = content.index("7日")
            existing = alice.post(
                f"/api/workspace/projects/{pid}/questions",
                json={
                    "passageId": sid,
                    "keypointTitle": "已有题目",
                    "startOffset": start,
                    "endOffset": start + len("7日"),
                    "submitForReview": True,
                },
            )
            assert existing.status_code in (200, 201), existing.text
            assert existing.json()["status"] == "pending_review"

            resp = _generate(alice, pid, sid, host)
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["skipped"] == 2
            assert body["rejected"] == []
            assert {item["answer"] for item in body["created"]} == {"双阶段提交", "7日内"}
            for item in body["created"]:
                assert item["before"] + item["answer"] + item["after"] == content
                assert item["status"] == "pending_review"


def test_candidate_limit_title_answer_and_reason_truncation(engine, monkeypatch):
    with FakeLLM() as fake:
        host = _configure_fake(monkeypatch, fake)
        terms = [f"甲{i:02d}号" for i in range(12)]
        content = "".join(f"第{i:02d}条规则对应的核心术语是甲{i:02d}号。" for i in range(12))
        candidates = [{"answer": "幻" * 100, "contextBefore": "", "keypointTitle": "超长幻觉", "reason": "幻觉"}]
        for index, term in enumerate(terms):
            candidates.append(
                {
                    "answer": term,
                    "contextBefore": "",
                    "keypointTitle": ("标" * 200) if index == 0 else "",
                    "reason": ("理" * 600) if index == 0 else f"理由{index}",
                }
            )
        fake.enqueue(content=_assistant_content(candidates))
        with _clients(engine) as make:
            alice = make("llm_limits", "password123", "上限截断")
            pid, sid = _setup_passage(alice, content)
            resp = _generate(alice, pid, sid, host)
            assert resp.status_code == 200, resp.text
            body = resp.json()
            created = body["created"]
            assert len(created) == 10
            assert [item["answer"] for item in created] == terms[:10]
            assert created[0]["keypointTitle"] == "标" * 120
            assert created[1]["keypointTitle"] == terms[1][:16]

            rejected = body["rejected"]
            assert len(rejected) == 3
            hallucinated = [item for item in rejected if item["answer"] == "幻" * 64]
            assert len(hallucinated) == 1
            assert "找不到" in hallucinated[0]["reason"]
            limit_rejected = {
                item["answer"]: item["reason"]
                for item in rejected
                if item["answer"] in {terms[10], terms[11]}
            }
            assert set(limit_rejected) == {terms[10], terms[11]}
            for reason in limit_rejected.values():
                assert "上限" in reason

            # Long reason must be truncated to the 500-char DB column width.
            assert not any("理" * 501 in value for value in _all_strings(body["created"]))
            question_rows = _rows_with_answer(engine, terms[0])
            assert len(question_rows) == 1
            for value in _all_strings(question_rows):
                assert "理" * 501 not in value
                if "理" * 100 in value:
                    assert len(value) <= 500
            for row in _audit_entries(engine, "extract_llm"):
                for value in _all_strings(row):
                    assert "理" * 501 not in value
                    if "理" * 100 in value:
                        assert len(value) <= 500


def test_only_first_fifty_model_candidates_are_processed(engine, monkeypatch):
    with FakeLLM() as fake:
        host = _configure_fake(monkeypatch, fake)
        content = "普通申请应在收到通知后7日内提交，额外术语是甲50号。"
        candidates = [
            _candidate(f"幻觉{i:02d}", keypoint_title="幻觉") for i in range(50)
        ]
        candidates.append(_candidate("甲50号", keypoint_title="第51个候选"))
        fake.enqueue(content=_assistant_content(candidates))
        with _clients(engine) as make:
            alice = make("llm_fifty", "password123", "前五十")
            pid, sid = _setup_passage(alice, content)
            resp = _generate(alice, pid, sid, host)
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["created"] == []
            assert body["skipped"] == 0
            assert len(body["rejected"]) == 50
            rejected_answers = {item["answer"] for item in body["rejected"]}
            assert "甲50号" not in rejected_answers
            assert isinstance(body["gapReason"], str)
            assert "停止出题" in body["gapReason"]


def test_unconfigured_and_remote_plaintext_http_return_503(engine, monkeypatch):
    with FakeLLM() as fake:
        # Default remote https without key is unconfigured; 503 precedes host mismatch.
        _clear_llm_env(monkeypatch)
        with _clients(engine) as make:
            alice = make("llm_unconfigured_default", "password123", "未配置默认")
            pid, sid = _setup_passage(alice, "普通申请应在收到通知后7日内提交。")
            status = alice.get("/api/workspace/llm/status").json()
            assert status["configured"] is False
            resp = _generate(alice, pid, sid, "mismatched.example:443")
            _assert_error(resp, 503)
            assert fake.calls == 0

        # Remote plaintext HTTP is unconfigured even with a synthetic key.
        monkeypatch.setenv(LLM_BASE_URL, "http://llm.example.test/v1")
        monkeypatch.setenv(LLM_MODEL, SYNTH_MODEL)
        monkeypatch.setenv(LLM_API_KEY, SYNTH_KEY)
        monkeypatch.delenv(LLM_TIMEOUT, raising=False)
        with _clients(engine) as make:
            bob = make("llm_unconfigured_plain", "password123", "未配置明文")
            pid, sid = _setup_passage(bob, "普通申请应在收到通知后7日内提交。")
            status = bob.get("/api/workspace/llm/status").json()
            assert status["configured"] is False
            resp = _generate(bob, pid, sid, "other.example:443")
            _assert_error(resp, 503)
            assert SYNTH_KEY not in resp.text
            assert fake.calls == 0


def test_confirmed_host_mismatch_returns_409_before_model_call(engine, monkeypatch):
    with FakeLLM() as fake:
        host = _configure_fake(monkeypatch, fake)
        fake.enqueue(content=_assistant_content([_candidate("7日", keypoint_title="期限")]))
        with _clients(engine) as make:
            alice = make("llm_host_mismatch", "password123", "接收方确认")
            pid, sid = _setup_passage(alice, "普通申请应在收到通知后7日内提交。")
            resp = _generate(alice, pid, sid, "changed-host.example:443")
            _assert_error(resp, 409)
            assert "接收方" in resp.json()["error"]
            assert fake.calls == 0

            ok = _generate(alice, pid, sid, host)
            assert ok.status_code == 200, ok.text
            assert fake.calls == 1


def test_prechecks_ownership_legacy_and_length_do_not_call_model(engine, monkeypatch):
    with FakeLLM() as fake:
        host = _configure_fake(monkeypatch, fake)
        with _clients(engine) as make:
            anon = make()
            alice = make("llm_precheck_alice", "password123", "外发检查甲")
            bob = make("llm_precheck_bob", "password123", "外发检查乙")
            pid, sid = _setup_passage(alice, "普通申请应在收到通知后7日内提交。", title="甲项目")
            bob_pid, bob_sid = _setup_passage(
                bob, "普通申请应在收到通知后30日内提交。", title="乙项目"
            )
            _ = bob_sid
            alice_pid2 = alice.post(
                "/api/workspace/projects", json={"title": "甲项目二"}
            ).json()["id"]
            url = _generate_url(pid, sid)

            _assert_error(anon.post(url, json={"confirmedHost": host}), 401)
            _assert_error(bob.post(url, json={"confirmedHost": host}), 404)
            _assert_error(
                bob.post(
                    _generate_url(bob_pid, sid), json={"confirmedHost": host}
                ),
                404,
            )
            _assert_error(
                alice.post(
                    _generate_url(alice_pid2, sid), json={"confirmedHost": host}
                ),
                404,
            )
            assert fake.calls == 0

            # Superseded (legacy) passage version -> 400; other user still gets 404 first.
            legacy_pid = alice.post(
                "/api/workspace/projects", json={"title": "旧版片段项目"}
            ).json()["id"]
            upload = alice.post(
                f"/api/workspace/projects/{legacy_pid}/documents?filename=legacy.txt",
                content="普通申请应在收到通知后7日内提交。".encode("utf-8"),
            )
            assert upload.status_code == 201, upload.text
            doc_id = upload.json()["document"]["id"]
            legacy_sid = upload.json()["passages"][0]["id"]
            replace = alice.put(
                f"/api/workspace/projects/{legacy_pid}/documents/{doc_id}/replace?filename=legacy_v2.txt",
                content="普通申请应在收到通知后10日内提交。".encode("utf-8"),
            )
            assert replace.status_code == 200, replace.text
            _assert_error(
                _generate(alice, legacy_pid, legacy_sid, host),
                400,
            )
            _assert_error(
                bob.post(
                    _generate_url(legacy_pid, legacy_sid), json={"confirmedHost": host}
                ),
                404,
            )

            base_sentence = "普通申请应在收到通知后7日内提交。"
            too_long = base_sentence + "乙" * (6001 - len(base_sentence))
            long_pid, long_sid = _setup_passage(alice, too_long, title="超长片段")
            _assert_error(_generate(alice, long_pid, long_sid, host), 400)
            assert fake.calls == 0


def test_passage_length_boundary_6000_allowed_and_6001_rejected(engine, monkeypatch):
    with FakeLLM() as fake:
        host = _configure_fake(monkeypatch, fake)
        base_sentence = "普通申请应在收到通知后7日内提交。"
        exact = base_sentence + "乙" * (6000 - len(base_sentence))
        assert len(exact) == 6000
        fake.enqueue(content=_assistant_content([_candidate("7日", keypoint_title="边界内")]))
        with _clients(engine) as make:
            alice = make("llm_length_6000", "password123", "六千边界")
            pid, sid = _setup_passage(alice, exact)
            ok = _generate(alice, pid, sid, host)
            assert ok.status_code == 200, ok.text
            assert [item["answer"] for item in ok.json()["created"]] == ["7日"]
            assert fake.calls == 1

            too_long = base_sentence + "乙" * (6001 - len(base_sentence))
            pid2, sid2 = _setup_passage(alice, too_long)
            rejected = _generate(alice, pid2, sid2, host)
            _assert_error(rejected, 400)
            assert fake.calls == 1


def test_length_precheck_precedes_unconfigured_503(engine, monkeypatch):
    _clear_llm_env(monkeypatch)
    base_sentence = "普通申请应在收到通知后7日内提交。"
    too_long = base_sentence + "乙" * (6001 - len(base_sentence))
    with _clients(engine) as make:
        alice = make("llm_order_length", "password123", "顺序超长")
        pid, sid = _setup_passage(alice, too_long)
        resp = _generate(alice, pid, sid, "any.example")
        _assert_error(resp, 400)


def test_invalid_timeout_env_falls_back_without_crashing(engine, monkeypatch):
    with FakeLLM() as fake:
        for index, raw_timeout in enumerate(("not-a-number", "-1", "0")):
            _configure_fake(monkeypatch, fake, timeout=raw_timeout)
            fake.enqueue(
                content=_assistant_content([_candidate("7日", keypoint_title="超时回退")])
            )
            with _clients(engine) as make:
                alice = make(f"llm_timeout_fallback_{index}", "password123", "超时回退")
                pid, sid = _setup_passage(alice, "普通申请应在收到通知后7日内提交。")
                resp = _generate(alice, pid, sid, fake.host)
                assert resp.status_code == 200, resp.text
                assert [item["answer"] for item in resp.json()["created"]] == ["7日"]


def test_conflict_passage_candidates_are_stored_suspended(engine, monkeypatch):
    with FakeLLM() as fake:
        host = _configure_fake(monkeypatch, fake)
        content = "普通申请应在收到通知后7日内提交。"
        fake.enqueue(content=_assistant_content([_candidate("7日", keypoint_title="冲突考点")]))
        with _clients(engine) as make:
            alice = make("llm_conflict_suspend", "password123", "冲突挂起")
            pid, sid = _setup_passage(alice, content)
            conflict = alice.put(
                f"/api/workspace/projects/{pid}/passages/{sid}/conflict",
                json={"hasConflict": True, "conflictNote": "合成冲突备注"},
            )
            assert conflict.status_code == 200, conflict.text
            resp = _generate(alice, pid, sid, host)
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["skipped"] == 0
            assert body["rejected"] == []
            assert len(body["created"]) == 1
            item = body["created"][0]
            assert item["answer"] == "7日"
            assert item["status"] == "suspended"
            assert item["publishable"] is False
            assert item["before"] + item["answer"] + item["after"] == content
            assert _audit_entries(engine, "extract_llm")


def test_generation_period_content_replace_returns_409_without_insert(engine, monkeypatch):
    with FakeLLM() as fake:
        host = _configure_fake(monkeypatch, fake)
        old_content = "普通申请应在收到通知后7日内提交。"
        new_content = "普通申请应在收到通知后10日内提交。"
        with _clients(engine) as make:
            alice = make("llm_race_replace", "password123", "生成期换版")
            pid = alice.post(
                "/api/workspace/projects", json={"title": "生成期换版项目"}
            ).json()["id"]
            upload = alice.post(
                f"/api/workspace/projects/{pid}/documents?filename=guide.txt",
                content=old_content.encode("utf-8"),
            )
            assert upload.status_code == 201, upload.text
            doc_id = upload.json()["document"]["id"]
            sid = upload.json()["passages"][0]["id"]

            fake.arm_block()
            fake.enqueue(
                content=_assistant_content([_candidate("7日", keypoint_title="换版前")]),
                block=True,
            )
            url = _generate_url(pid, sid)
            thread, result = _post_in_thread(alice, url, {"confirmedHost": host})
            assert fake.wait_blocked(5), "fake model did not receive the outbound request"
            try:
                replaced = alice.put(
                    f"/api/workspace/projects/{pid}/documents/{doc_id}/replace?filename=guide_v2.txt",
                    content=new_content.encode("utf-8"),
                )
                assert replaced.status_code == 200, replaced.text
            finally:
                fake.release()
            resp = _collect_thread_response(thread, result, fake)
            _assert_error(resp, 409)
            assert fake.calls == 1
            assert _rows_with_answer(engine, "7日") == []

            # Lock must be released after the 409, and later generation works.
            pid2, sid2 = _setup_passage(
                alice, "普通申请应在收到通知后30日内提交。", title="锁释放复验"
            )
            fake.enqueue(
                content=_assistant_content([_candidate("30日", keypoint_title="复验")])
            )
            ok = _generate(alice, pid2, sid2, host)
            assert ok.status_code == 200, ok.text
            assert [item["answer"] for item in ok.json()["created"]] == ["30日"]


def test_generation_period_conflict_flag_or_note_change_returns_409(engine, monkeypatch):
    with FakeLLM() as fake:
        host = _configure_fake(monkeypatch, fake)
        cases = [
            (
                "7日",
                "普通申请应在收到通知后7日内提交。",
                False,
                None,
                "生成期间标记冲突",
            ),
            (
                "10日",
                "普通申请应在收到通知后10日内提交。",
                True,
                "旧冲突备注",
                "生成期间更新冲突备注",
            ),
        ]
        with _clients(engine) as make:
            alice = make("llm_race_conflict", "password123", "生成期冲突")
            for index, (answer, content, pre_conflict, old_note, new_note) in enumerate(cases):
                pid, sid = _setup_passage(alice, content, title=f"冲突竞态{index}")
                if pre_conflict:
                    initial = alice.put(
                        f"/api/workspace/projects/{pid}/passages/{sid}/conflict",
                        json={"hasConflict": True, "conflictNote": old_note},
                    )
                    assert initial.status_code == 200, initial.text

                fake.arm_block()
                fake.enqueue(
                    content=_assistant_content(
                        [_candidate(answer, keypoint_title="竞态候选")]
                    ),
                    block=True,
                )
                url = _generate_url(pid, sid)
                thread, result = _post_in_thread(alice, url, {"confirmedHost": host})
                assert fake.wait_blocked(5), "fake model did not receive the outbound request"
                try:
                    mutation = alice.put(
                        f"/api/workspace/projects/{pid}/passages/{sid}/conflict",
                        json={"hasConflict": True, "conflictNote": new_note},
                    )
                    assert mutation.status_code == 200, mutation.text
                finally:
                    fake.release()
                resp = _collect_thread_response(thread, result, fake)
                _assert_error(resp, 409)
                assert _rows_with_answer(engine, answer) == []

                # Retrying under the final conflict state succeeds as suspended.
                fake.enqueue(
                    content=_assistant_content(
                        [_candidate(answer, keypoint_title="竞态候选")]
                    )
                )
                retry = _generate(alice, pid, sid, host)
                assert retry.status_code == 200, retry.text
                created = retry.json()["created"]
                assert len(created) == 1
                assert created[0]["status"] == "suspended"


def test_same_user_concurrency_429_and_lock_released_after_failures(engine, monkeypatch):
    with FakeLLM() as fake:
        host = _configure_fake(monkeypatch, fake, timeout="10")
        with _clients(engine) as make:
            alice = make("llm_concurrency_same", "password123", "同用户并发")
            alice_second = make()
            _login(alice_second, "llm_concurrency_same", "password123")
            pid, sid = _setup_passage(alice, "普通申请应在收到通知后7日内提交。")
            url = _generate_url(pid, sid)

            fake.arm_block()
            fake.enqueue(
                content=_assistant_content([_candidate("7日", keypoint_title="先到先生成")]),
                block=True,
            )
            thread, result = _post_in_thread(alice, url, {"confirmedHost": host})
            assert fake.wait_blocked(5), "first request did not reach the fake model"
            try:
                second = alice_second.post(url, json={"confirmedHost": host})
                _assert_error(second, 429)
                # Host mismatch is checked before the concurrency lock.
                mismatch = alice_second.post(
                    url, json={"confirmedHost": "other-host.example:443"}
                )
                _assert_error(mismatch, 409)
                assert fake.calls == 1
            finally:
                fake.release()
            first = _collect_thread_response(thread, result, fake)
            assert first.status_code == 200, first.text
            assert [item["answer"] for item in first.json()["created"]] == ["7日"]

            # A 502 failure must release the lock.
            fake.enqueue(status=500, raw=b"UPSTREAM_SECRET_CONCURRENCY_BODY")
            failed = alice.post(url, json={"confirmedHost": host})
            _assert_error(failed, 502)
            assert fake.calls == 2

            pid2, sid2 = _setup_passage(
                alice, "普通申请应在收到通知后30日内提交。", title="失败后锁释放"
            )
            fake.enqueue(
                content=_assistant_content([_candidate("30日", keypoint_title="锁释放")])
            )
            recovered = _generate(alice, pid2, sid2, host)
            assert recovered.status_code == 200, recovered.text
            assert [item["answer"] for item in recovered.json()["created"]] == ["30日"]
            assert fake.calls == 3


def test_concurrent_generation_by_different_users_does_not_block(engine, monkeypatch):
    with FakeLLM() as fake:
        host = _configure_fake(monkeypatch, fake, timeout="10")
        with _clients(engine) as make:
            alice = make("llm_concurrency_alice", "password123", "并发甲")
            bob = make("llm_concurrency_bob", "password123", "并发乙")
            pid_a, sid_a = _setup_passage(
                alice, "普通申请应在收到通知后7日内提交。", title="并发项目甲"
            )
            pid_b, sid_b = _setup_passage(
                bob, "普通申请应在收到通知后30日内提交。", title="并发项目乙"
            )
            fake.arm_block()
            fake.enqueue(
                content=_assistant_content([_candidate("7日", keypoint_title="甲")]),
                block=True,
            )
            fake.enqueue(
                content=_assistant_content([_candidate("30日", keypoint_title="乙")])
            )

            thread_a, result_a = _post_in_thread(
                alice, _generate_url(pid_a, sid_a), {"confirmedHost": host}
            )
            assert fake.wait_blocked(5), "Alice's request did not reach the fake model"
            try:
                thread_b, result_b = _post_in_thread(
                    bob, _generate_url(pid_b, sid_b), {"confirmedHost": host}
                )
                thread_b.join(timeout=8)
                if thread_b.is_alive():
                    pytest.fail("different user's generation was blocked by another user's lock")
                if "exc" in result_b:
                    raise result_b["exc"]
                resp_b = result_b["resp"]
                assert resp_b.status_code == 200, resp_b.text
                assert [item["answer"] for item in resp_b.json()["created"]] == ["30日"]
                assert fake.calls == 2
            finally:
                fake.release()
            resp_a = _collect_thread_response(thread_a, result_a, fake)
            assert resp_a.status_code == 200, resp_a.text
            assert [item["answer"] for item in resp_a.json()["created"]] == ["7日"]
            assert fake.calls == 2


def test_upstream_errors_return_502_generic_and_redact(engine, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    markers = [
        "UPSTREAM_SECRET_HTTP_500",
        "UPSTREAM_SECRET_RAW_NOT_JSON",
        "UPSTREAM_SECRET_ASSISTANT_NOT_JSON",
        "UPSTREAM_SECRET_WRONG_STRUCTURE",
        "UPSTREAM_SECRET_CANDIDATES_TYPE",
        "UPSTREAM_SECRET_TOP_LEVEL_ARRAY",
    ]
    behaviors = [
        {"status": 500, "raw": markers[0].encode("utf-8")},
        {"status": 200, "raw": markers[1].encode("utf-8")},
        {"content": f"这不是JSON {markers[2]}"},
        {"content": json.dumps({markers[3]: 1}, ensure_ascii=False)},
        {"content": json.dumps({"candidates": markers[4]}, ensure_ascii=False)},
        {"content": json.dumps([{"answer": markers[5]}], ensure_ascii=False)},
    ]
    with FakeLLM() as fake:
        host = _configure_fake(monkeypatch, fake)
        with _clients(engine) as make:
            alice = make("llm_upstream_errors", "password123", "上游错误")
            pid, sid = _setup_passage(alice, "普通申请应在收到通知后7日内提交。")
            for marker, behavior in zip(markers, behaviors):
                fake.enqueue(**behavior)
                caplog.clear()
                before = fake.calls
                resp = _generate(alice, pid, sid, host)
                assert fake.calls == before + 1
                _assert_generic_cjk_error(resp, 502)
                assert SYNTH_KEY not in resp.text
                assert SYNTH_KEY not in caplog.text
                assert marker not in resp.text
                assert marker not in caplog.text
                assert _rows_with_answer(engine, "7日") == []

            # The lock must be released after all upstream failures.
            fake.enqueue(
                content=_assistant_content([_candidate("7日", keypoint_title="恢复")])
            )
            ok = _generate(alice, pid, sid, host)
            assert ok.status_code == 200, ok.text
            assert [item["answer"] for item in ok.json()["created"]] == ["7日"]


def test_upstream_redirect_is_not_followed(engine, monkeypatch):
    with FakeLLM() as fake:
        host = _configure_fake(monkeypatch, fake)
        fake.enqueue(
            status=302,
            raw=b"",
            headers={"Location": "/redirected-success"},
        )
        fake.enqueue(
            content=_assistant_content([_candidate("7日", keypoint_title="不应被访问")])
        )
        with _clients(engine) as make:
            alice = make("llm_redirect", "password123", "重定向")
            pid, sid = _setup_passage(alice, "普通申请应在收到通知后7日内提交。")
            resp = _generate(alice, pid, sid, host)
            _assert_generic_cjk_error(resp, 502)
            assert fake.calls == 1
            assert all("redirected-success" not in item["path"] for item in fake.requests)
            assert _rows_with_answer(engine, "7日") == []


def test_upstream_timeout_returns_502_and_releases_lock(engine, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    with FakeLLM() as fake:
        host = _configure_fake(monkeypatch, fake, timeout="0.25")
        with _clients(engine) as make:
            alice = make("llm_timeout", "password123", "上游超时")
            pid, sid = _setup_passage(alice, "普通申请应在收到通知后7日内提交。")
            fake.arm_block()
            fake.enqueue(
                content=_assistant_content([_candidate("7日", keypoint_title="超时")]),
                block=True,
            )
            caplog.clear()
            started = time.monotonic()
            try:
                resp = _generate(alice, pid, sid, host)
            finally:
                fake.release()
            elapsed = time.monotonic() - started
            _assert_generic_cjk_error(resp, 502)
            assert elapsed < 5, "configured decimal timeout was not honored"
            assert fake.calls == 1
            assert SYNTH_KEY not in resp.text
            assert SYNTH_KEY not in caplog.text
            assert _rows_with_answer(engine, "7日") == []

            fake.enqueue(
                content=_assistant_content([_candidate("7日", keypoint_title="超时后恢复")])
            )
            ok = _generate(alice, pid, sid, host)
            assert ok.status_code == 200, ok.text
            assert [item["answer"] for item in ok.json()["created"]] == ["7日"]
            assert fake.calls == 2
