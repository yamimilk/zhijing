from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from apps.api import llm


def candidate(answer, prefix=""):
    return dict(answer=answer, contextBefore=prefix, keypointTitle="", reason="")


def test_overlapping_offsets():
    with pytest.raises(ValueError, match="多次"):
        llm.locate("aaa", "aa", "")
    assert llm.locate("aaa", "aa", "a") == 1


def test_bad_fields_and_unicode():
    p = SimpleNamespace(content="😀提交后七天内处理完成。", has_conflict=False, conflict_note="")
    created, rejected, skipped = llm.validate(
        p, [None, candidate("七天"), candidate("七天"), candidate("八天"), candidate("七天", 5)], set())
    assert (len(created), len(rejected), skipped) == (1, 3, 1)
    assert created[0]["startOffset"] == 4


def test_slot_released_on_exception():
    with pytest.raises(HTTPException) as err:
        with llm.generation_slot("a"), llm.generation_slot("b"), llm.generation_slot("a"):
            pytest.fail("duplicate slot")
    assert err.value.status_code == 429
    with llm.generation_slot("a"):
        pass


@pytest.mark.parametrize("base", ["http://127.0.0.1:1337/v1", "http://[::1]:1337", "http://localhost"])
def test_loopback(monkeypatch, base):
    monkeypatch.setenv("ZHIJING_LLM_BASE_URL", base)
    monkeypatch.delenv("ZHIJING_LLM_API_KEY", raising=False)
    monkeypatch.setenv("ZHIJING_LLM_TIMEOUT", "nan")
    cfg = llm.settings()
    assert cfg.status()["configured"] and cfg.timeout == 60


def test_secret_not_in_status(monkeypatch):
    monkeypatch.setenv("ZHIJING_LLM_API_KEY", "synthetic-key")
    monkeypatch.setenv("ZHIJING_LLM_BASE_URL", "https://example.invalid:8080/private?key=synthetic")
    cfg = llm.settings()
    assert cfg.host == "example.invalid:8080"
    assert "synthetic" not in str(cfg.status()) + repr(cfg)
