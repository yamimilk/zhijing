import hashlib
import re
import uuid

MIN_CONTEXT_CHARS = 4
MAX_ANSWER_LENGTH = 8192

ALLOWED_TRANSITIONS = {
    ("draft", "submit"): "pending_review",
    ("pending_review", "approve"): "approved",
    ("pending_review", "reject"): "rejected",
    ("draft", "reject"): "rejected",
    ("approved", "suspend"): "suspended",
    ("pending_review", "suspend"): "suspended",
    ("rejected", "reopen"): "draft",
    ("suspended", "reopen"): "pending_review",
}

_RULE_PATTERNS = [
    (
        "术语标注",
        "规则识别原文中显式标注的核心术语/条款",
        re.compile(r"[【「《]([^】」》\s]{1,24})[】」》]"),
    ),
    (
        "定义要点",
        "规则识别原文中的明确定义短语",
        re.compile(r"(?:称为|是指|定义为)([^，。；！？\s]{2,18})"),
    ),
    (
        "数量与时限",
        "规则识别原文中的明确数值与单位限定",
        re.compile(r"([0-9一二三四五六七八九十百千万]+(?:\.[0-9]+)?(?:个?工作日|日|天|小时|分钟|秒|位|字节|克|毫升|%|条|款|级))"),
    ),
]


def new_project_id() -> str:
    return f"prj_u_{uuid.uuid4().hex[:16]}"


def new_passage_id() -> str:
    return f"src_{uuid.uuid4().hex[:16]}"


def new_question_id() -> str:
    return f"qst_u_{uuid.uuid4().hex[:16]}"


def new_audit_id() -> str:
    return f"aud_{uuid.uuid4().hex[:16]}"


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def chapter_stable_id(project_id: str, chapter_title: str) -> str:
    digest = hashlib.sha256(f"{project_id}\x1f{chapter_title}".encode("utf-8")).hexdigest()[:12]
    return f"chp_u_{digest}"


def verify_cloze_evidence(
    source_content: str,
    start_offset: int,
    end_offset: int,
    *,
    passage_has_conflict: bool = False,
    conflict_note: str = "",
) -> dict:
    """Programmatic verification gate for cloze questions against immutable source text."""
    reasons: list[str] = []
    if not isinstance(source_content, str) or not source_content.strip():
        return {
            "evidenceOk": False,
            "publishable": False,
            "blockReasons": ["原文片段为空，证据不足"],
            "before": "",
            "answer": "",
            "after": "",
        }
    if (
        isinstance(start_offset, bool)
        or isinstance(end_offset, bool)
        or not isinstance(start_offset, int)
        or not isinstance(end_offset, int)
    ):
        return {
            "evidenceOk": False,
            "publishable": False,
            "blockReasons": ["遮挡区间起止位置须为整数"],
            "before": "",
            "answer": "",
            "after": "",
        }
    if not (0 <= start_offset < end_offset <= len(source_content)):
        return {
            "evidenceOk": False,
            "publishable": False,
            "blockReasons": ["遮挡区间越界，无法回读原文"],
            "before": "",
            "answer": "",
            "after": "",
        }

    before = source_content[:start_offset]
    answer = source_content[start_offset:end_offset]
    after = source_content[end_offset:]

    if not answer.strip():
        reasons.append("挖空答案不能为空白字符")
    elif answer != answer.strip():
        reasons.append("挖空区间不应包含首尾空白字符")
    elif len(answer) > MAX_ANSWER_LENGTH:
        reasons.append(f"挖空答案长度不能超过 {MAX_ANSWER_LENGTH} 个字符")

    if len((before + after).strip()) < MIN_CONTEXT_CHARS:
        reasons.append("原文上下文不足，题面无法独立理解")

    if before + answer + after != source_content:
        reasons.append("按区间回填答案后与原句不一致")

    evidence_ok = len(reasons) == 0
    if passage_has_conflict:
        detail = f"：{conflict_note.strip()}" if conflict_note.strip() else ""
        reasons.append(f"关联原文存在未决冲突{detail}")

    return {
        "evidenceOk": evidence_ok,
        "publishable": evidence_ok and not passage_has_conflict,
        "blockReasons": reasons,
        "before": before,
        "answer": answer,
        "after": after,
    }


def extract_rule_candidates(
    source_content: str,
    *,
    passage_has_conflict: bool = False,
    conflict_note: str = "",
) -> list[dict]:
    """Deterministic rule-based candidate extractor (no external LLM calls)."""
    candidates: list[dict] = []
    used_spans: list[tuple[int, int]] = []

    for label, reason, pattern in _RULE_PATTERNS:
        for match in pattern.finditer(source_content):
            start, end = match.span(1)
            if any(not (end <= s or start >= e) for s, e in used_spans):
                continue
            check = verify_cloze_evidence(
                source_content,
                start,
                end,
                passage_has_conflict=passage_has_conflict,
                conflict_note=conflict_note,
            )
            if not check["evidenceOk"]:
                continue
            used_spans.append((start, end))
            candidates.append(
                {
                    "startOffset": start,
                    "endOffset": end,
                    "keypointTitle": f"{label} · {check['answer'][:16]}",
                    "reason": reason,
                    "before": check["before"],
                    "answer": check["answer"],
                    "after": check["after"],
                    "publishable": check["publishable"],
                    "blockReasons": check["blockReasons"],
                }
            )
    candidates.sort(key=lambda item: item["startOffset"])
    return candidates
