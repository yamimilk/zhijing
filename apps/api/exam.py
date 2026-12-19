"""Pure parser and classifier for study materials, exams, and question banks.

Public interface:
    analyze(text: str) -> dict
        Returns:
            {
                "type": "material" | "exam" | "exam_with_answers" | "bank",
                "items": [{"title": str, "question": str, "answer": str}, ...],
            }

Invariants:
    - Every non-empty item["answer"] is guaranteed to be a contiguous substring
      of the original input ``text`` with no leading/trailing whitespace.
    - Missing or ambiguous (e.g. duplicate-numbered) answers are never guessed
      and always yield ``""``.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import re


_VALID_TYPES = ("material", "exam", "exam_with_answers", "bank")

_CN_DIGITS = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}

_NUM_TOKEN = r"(?:\d{1,3}|[一二三四五六七八九十百]{1,4})"
_SCORE_SUFFIX = r"(?:\s*[（(]\s*(?:共\s*|每题\s*|本大题共\s*)?\d+(?:\.\d+)?\s*分[^）)]*[）)])?"

# Page break / page number noise lines (conservative to avoid matching answers like "3/8")
_PAGE_NOISE_PATTERNS = (
    re.compile(
        r"^[-—–=~*_·\s【\[（(]*第\s*\d+\s*页(?:\s*[/／,，、]?\s*(?:共\s*\d+\s*页|[（(]共\s*\d+\s*页[）)]))?[-—–=~*_·\s】\]）)]*$"
    ),
    re.compile(r"^[-—–=~*_·\s]*共\s*\d+\s*页\s*第\s*\d+\s*页[-—–=~*_·\s]*$"),
    re.compile(r"^[-—–=~*_·\s]*page\s*\d+(?:\s*(?:of|/)\s*\d+)?[-—–=~*_·\s]*$", re.IGNORECASE),
    re.compile(r"^[-—–~]\s*\d{1,4}\s*[-—–~]$"),
    re.compile(r"^[-=_*]{4,}$"),
)

# Multi-case exam headers: 试题一（20分）, 案例一, 案例分析一, etc.
_CASE_HEADER_RE = re.compile(
    rf"^(?P<open>[【\[])?\s*(?P<kind>试题|案例分析题|案例分析|案例题|案例)\s*(?P<num>{_NUM_TOKEN})\s*(?P<close>[】\]])?"
    rf"(?P<score>{_SCORE_SUFFIX})(?P<after>.*)$"
)

# Sub-question headers inside a case: 【问题1】（5分）, 问题1：, 问题一, etc.
_SUBQ_HEADER_RE = re.compile(
    rf"^(?P<open>[【\[（(])?\s*问题\s*(?P<num>{_NUM_TOKEN})\s*(?P<close>[】\]）)])?"
    rf"(?P<score>{_SCORE_SUFFIX})(?P<after>.*)$"
)
_SUBQ_RANGE_GUARD_RE = re.compile(r"^\s*(?:至|到|和|与|及|[、\-~～]\s*问题)")

# Answer section / label headers
_ANSWER_HEADER_RE = re.compile(
    r"^(?P<open>[【\[])?\s*(?P<label>(?:参考|标准|正确)?答案(?:[及与和]解析)?|参考解答|标准解答)\s*(?P<close>[】\]])?"
    r"(?P<sep>\s*[:：])?(?P<rest>.*)$"
)

# Short inline answer prefix for numbered / Q&A items: 答：...
_SHORT_ANS_PREFIX_RE = re.compile(r"^(?:[【\[]\s*答\s*[】\]]\s*[:：]?|答\s*[:：])(?P<rest>.*)$")

# Inline answer embedded at end of a question/option line: ... 答案：B / ... 【参考答案】B
_INLINE_TAIL_ANS_RE = re.compile(
    r"(?P<prefix>\s+)(?P<marker>(?:[【\[]\s*(?:参考|标准|正确)?答案\s*[】\]]|(?:参考|标准|正确)?答案\s*[:：]))\s*(?P<ans>.+?)\s*$"
)

# Inline analysis embedded after an inline answer on the same line: 答案：B  解析：...
_INLINE_TAIL_ANALYSIS_RE = re.compile(
    r"\s+(?:[【\[]\s*(?:试题|参考|答案|考点)?解析\s*[】\]]|(?:试题|参考|答案|考点)?解析\s*[:：])"
)

# Explanation / analysis section headers (terminate preceding answer)
_ANALYSIS_HEADER_RE = re.compile(
    r"^(?P<open>[【\[])?\s*(?P<label>(?:试题|参考|答案|考点)?解析|试题分析|解题思路|思路点拨|考点分析|点评)\s*(?P<close>[】\]])?"
    r"(?P<sep>\s*[:：])?(?P<rest>.*)$"
)

# Exam section headers: 一、单项选择题（每题2分）, 二、简答题, etc.
_SECTION_HEADER_RE = re.compile(
    r"^(?P<num>[一二三四五六七八九十]+)\s*[、.．]\s*"
    r"(?P<title>(?:单项选择|多项选择|不定项选择|单选|多选|选择|判断|是非|填空|简答|问答|论述|名词解释|计算|材料分析|综合分析|综合|案例分析|案例|分析|客观|主观)题?.*)$"
)

# Numbered question start: 1. / 1、 / 1． / 1) / 1） / 第1题 / 【第1题】 / 题目1 / Q1.
_NUMBERED_Q_RE = re.compile(
    r"^(?:"
    r"(?:[【\[]\s*)?第\s*(?P<num_zh>\d{1,4})\s*题(?:\s*[】\]])?(?P<sep_zh>\s*[:：.．、)）]|\s|$)"
    r"|(?:[【\[]\s*)?题目\s*(?P<num_tm>\d{1,4})(?:\s*[】\]])?(?P<sep_tm>\s*[:：.．、)）]|\s|$)"
    r"|Q\s*(?P<num_q>\d{1,4})(?P<sep_q>\s*[:：.．、)）])"
    r"|(?P<num_d>\d{1,4})(?P<sep_d>[、．)）]|\.(?!\d))"
    r")(?P<rest>.*)$",
    re.IGNORECASE,
)

# Multiple-choice option line: A. ... / A、... / (A) ...
_OPTION_LINE_RE = re.compile(r"^(?:[（(]\s*)?[A-F](?:\s*[）)]|[.．、)）:])\s*\S")

# Inline multi-item answer key on one line: 1. A  2. B  3. C
_COMPACT_ANS_ITEM_RE = re.compile(
    r"(?:^|\s)(?:第\s*(?P<n1>\d{1,4})\s*题\s*[:：.．、)?）]?|(?P<n2>\d{1,4})\s*(?:[、．)）:：]|\.(?!\d)))"
)

# Range answer key: 1-5: ABCDA or 1～5 ABCDA
_RANGE_ANS_RE = re.compile(
    r"^\s*(?P<start>\d{1,4})\s*[-—–~～至]\s*(?P<end>\d{1,4})\s*[:：.\s]\s*(?P<letters>[A-Fa-f√×对错]+)\s*$"
)

# Classification & question-cue regexes
_EXAM_DOC_HEADER_RE = re.compile(
    r"(?:真题|试卷|模拟卷|模拟题|考试卷|考试题|笔试|满分\s*\d+|考试时间|总分\s*\d+|每题\s*\d+(?:\.\d+)?\s*分|[（(]\s*(?:共\s*)?\d+(?:\.\d+)?\s*分\s*[）)])"
)
_BANK_DOC_HEADER_RE = re.compile(r"(?:题库|刷题|习题集|练习题集|考点题库|精选习题)")
_QUESTION_CUE_RE = re.compile(
    r"(?:[？?]|_{2,}|[（(]\s*[）)]|下列|以下|关于.{1,24}(?:正确|错误|说法)|不属于|不包括|简述|试述|论述|请指出|请说明|请分析|请问|请列举|请计算|判断对错)"
)
_INLINE_PAREN_ANS_RE = re.compile(r"[（(]\s*(?P<ans>[A-F]{1,6}|[√×对错]|正确|错误)\s*[）)]")
_LINE_BREAK_RE = re.compile(r"\r\n|\n|\r|\f")


@dataclass(frozen=True)
class _Line:
    idx: int
    start: int
    end: int
    raw: str
    stripped: str


@dataclass
class _SubQuestion:
    num: int
    label: str
    score: str
    lines: list[str] = field(default_factory=list)


@dataclass
class _SubAnswer:
    num: int | None
    has_explicit_num: bool
    start_char: int = -1
    end_char: int = -1
    attached_q_idx: int | None = None


@dataclass
class _CaseBlock:
    case_num: int
    kind: str
    label: str
    score: str
    bg_lines: list[str] = field(default_factory=list)
    questions: list[_SubQuestion] = field(default_factory=list)
    inline_answers: list[_SubAnswer] = field(default_factory=list)
    has_answer_section: bool = False


@dataclass
class _GlobalAnsCase:
    case_num: int
    answers: list[_SubAnswer] = field(default_factory=list)


@dataclass
class _NumberedItem:
    num: int
    section_num: str
    section_title: str
    question_lines: list[str] = field(default_factory=list)
    answer_start: int = -1
    answer_end: int = -1
    has_inline_answer: bool = False
    has_options: bool = False


def _split_lines(text: str) -> list[_Line]:
    lines: list[_Line] = []
    pos = 0
    idx = 0
    for m in _LINE_BREAK_RE.finditer(text):
        end = m.start()
        raw = text[pos:end]
        lines.append(_Line(idx=idx, start=pos, end=end, raw=raw, stripped=raw.strip()))
        idx += 1
        pos = m.end()
    if pos < len(text) or not lines:
        raw = text[pos:]
        lines.append(_Line(idx=idx, start=pos, end=len(text), raw=raw, stripped=raw.strip()))
    return lines


def _parse_num(token: str) -> int | None:
    s = token.strip()
    if not s:
        return None
    if s.isdigit():
        val = int(s)
        return val if val > 0 else None
    if not all(ch in _CN_DIGITS or ch in ("十", "百") for ch in s):
        return None
    total = 0
    current = 0
    for ch in s:
        if ch in _CN_DIGITS:
            current = _CN_DIGITS[ch]
        elif ch == "十":
            total += (current if current else 1) * 10
            current = 0
        elif ch == "百":
            total += (current if current else 1) * 100
            current = 0
    total += current
    return total if total > 0 else None


def _brackets_balanced(open_b: str | None, close_b: str | None) -> bool:
    if not open_b and not close_b:
        return True
    return (open_b, close_b) in (("【", "】"), ("[", "]"), ("（", "）"), ("(", ")"))


def _is_page_noise(stripped: str) -> bool:
    if not stripped:
        return True
    return any(p.match(stripped) for p in _PAGE_NOISE_PATTERNS)


def _match_case_header(line: _Line) -> tuple[int, str, str, str, str] | None:
    """Return (case_num, kind, label, score, rest) or None."""
    s = line.stripped
    if not s:
        return None
    m = _CASE_HEADER_RE.match(s)
    if not m:
        return None
    open_b, close_b = m.group("open"), m.group("close")
    if not _brackets_balanced(open_b, close_b):
        return None
    num_raw = m.group("num")
    num = _parse_num(num_raw)
    if num is None or num > 50:
        return None
    kind = m.group("kind")
    score = (m.group("score") or "").strip()
    after = m.group("after") or ""

    # Guard against narrative prose like "案例一是典型项目" when no brackets/score
    if not open_b and not score and after:
        if not re.match(r"^(?:\s|[:：、.\-—])", after):
            return None

    rest = re.sub(r"^\s*[:：、.\-—]?\s*", "", after).strip()
    label = f"{kind}{num_raw}"
    return num, kind, label, score, rest


def _match_subq_header(line: _Line) -> tuple[int, str, str, str, int] | None:
    """Return (subq_num, label, score, rest_text, rest_char_offset_in_text) or None."""
    s = line.stripped
    if not s:
        return None
    m = _SUBQ_HEADER_RE.match(s)
    if not m:
        return None
    open_b, close_b = m.group("open"), m.group("close")
    if not _brackets_balanced(open_b, close_b):
        return None
    num_raw = m.group("num")
    num = _parse_num(num_raw)
    if num is None or num > 50:
        return None
    score = (m.group("score") or "").strip()
    after = m.group("after") or ""

    if _SUBQ_RANGE_GUARD_RE.match(after):
        return None
    if not open_b and not score and after:
        if not re.match(r"^(?:\s|[:：、.．])", after):
            return None

    # Compute exact start offset of inline body text in original ``text``
    lead_ws = len(line.raw) - len(line.raw.lstrip())
    after_offset_in_stripped = m.start("after")
    sep_m = re.match(r"^(\s*[:：、.．]?\s*)", after)
    sep_len = len(sep_m.group(1)) if sep_m else 0
    rest_text = after[sep_len:].strip()
    rest_char_start = line.start + lead_ws + after_offset_in_stripped + sep_len if rest_text else -1

    label = f"问题{num_raw}"
    return num, label, score, rest_text, rest_char_start


def _match_answer_header(line: _Line, *, allow_short_da: bool = False) -> tuple[bool, str, int] | None:
    """Return (includes_analysis, rest_text, rest_char_offset) or None."""
    s = line.stripped
    if not s:
        return None
    lead_ws = len(line.raw) - len(line.raw.lstrip())

    m = _ANSWER_HEADER_RE.match(s)
    if m:
        open_b, close_b = m.group("open"), m.group("close")
        if not _brackets_balanced(open_b, close_b):
            return None
        sep = m.group("sep")
        rest_raw = m.group("rest") or ""
        rest_stripped = rest_raw.strip()
        if not open_b and not sep and rest_stripped:
            return None
        includes_analysis = "解析" in m.group("label")
        if rest_stripped:
            rest_lead = len(rest_raw) - len(rest_raw.lstrip())
            rest_char_start = line.start + lead_ws + m.start("rest") + rest_lead
        else:
            rest_char_start = -1
        return includes_analysis, rest_stripped, rest_char_start

    if allow_short_da:
        ms = _SHORT_ANS_PREFIX_RE.match(s)
        if ms:
            rest_raw = ms.group("rest") or ""
            rest_stripped = rest_raw.strip()
            if rest_stripped:
                rest_lead = len(rest_raw) - len(rest_raw.lstrip())
                rest_char_start = line.start + lead_ws + ms.start("rest") + rest_lead
            else:
                rest_char_start = -1
            return False, rest_stripped, rest_char_start

    return None


def _match_analysis_header(line: _Line) -> bool:
    s = line.stripped
    if not s:
        return False
    m = _ANALYSIS_HEADER_RE.match(s)
    if not m:
        return False
    open_b, close_b = m.group("open"), m.group("close")
    if not _brackets_balanced(open_b, close_b):
        return False
    sep = m.group("sep")
    rest = (m.group("rest") or "").strip()
    if not open_b and not sep and rest:
        return False
    return True


def _match_numbered_q(line: _Line) -> tuple[int, str, int] | None:
    """Return (q_num, rest_text, rest_char_offset) or None."""
    s = line.stripped
    if not s:
        return None
    m = _NUMBERED_Q_RE.match(s)
    if not m:
        return None
    num_str = m.group("num_zh") or m.group("num_tm") or m.group("num_q") or m.group("num_d")
    if not num_str:
        return None
    num = int(num_str)
    if num <= 0 or num > 9999:
        return None
    rest_raw = m.group("rest") or ""
    rest = rest_raw.strip()
    lead_ws = len(line.raw) - len(line.raw.lstrip())
    if rest:
        rest_lead = len(rest_raw) - len(rest_raw.lstrip())
        rest_offset = line.start + lead_ws + m.start("rest") + rest_lead
    else:
        rest_offset = -1
    return num, rest, rest_offset


def _clean_joined_lines(lines: list[str]) -> str:
    cleaned: list[str] = []
    prev_blank = True
    for raw in lines:
        s = raw.strip()
        if not s:
            if not prev_blank:
                cleaned.append("")
                prev_blank = True
            continue
        if _is_page_noise(s):
            continue
        cleaned.append(raw.rstrip())
        prev_blank = False
    while cleaned and not cleaned[-1]:
        cleaned.pop()
    return "\n".join(cleaned).strip()


def _slice_answer(text: str, start: int, end: int) -> str:
    if start < 0 or end <= start or end > len(text):
        return ""
    ans = text[start:end].strip()
    if not ans:
        return ""
    return ans if ans in text else ""


def _next_meaningful_line(lines: list[_Line], start_idx: int) -> _Line | None:
    for i in range(start_idx, len(lines)):
        if not _is_page_noise(lines[i].stripped):
            return lines[i]
    return None


def _lookahead_has_analysis_before_case(lines: list[_Line], start_idx: int) -> bool:
    """Check if another analysis header appears before the next case/subq header."""
    for i in range(start_idx, len(lines)):
        ln = lines[i]
        if _is_page_noise(ln.stripped):
            continue
        if _match_case_header(ln) or _match_subq_header(ln):
            return False
        if _match_analysis_header(ln):
            return True
    return False


def _parse_multi_case(text: str, lines: list[_Line]) -> tuple[list[dict], bool, int]:
    """Parse multi-case exam structure.

    Returns: (items, has_valid_cases, first_case_line_idx)
    """
    case_indices = [ln.idx for ln in lines if _match_case_header(ln) is not None]
    if not case_indices:
        return [], False, -1

    first_case_idx = case_indices[0]
    cases: list[_CaseBlock] = []
    global_ans_cases: list[_GlobalAnsCase] = []

    state = "PREAMBLE"
    cur_case: _CaseBlock | None = None
    cur_q: _SubQuestion | None = None
    cur_ans: _SubAnswer | None = None
    cur_global_case: _GlobalAnsCase | None = None

    ans_includes_analysis = False
    global_includes_analysis = False
    analysis_seen_subqs: set[int] = set()

    def close_ans() -> None:
        nonlocal cur_ans
        cur_ans = None

    def open_case(m_tuple: tuple[int, str, str, str, str]) -> None:
        nonlocal state, cur_case, cur_q, cur_ans, ans_includes_analysis, analysis_seen_subqs
        close_ans()
        c_num, kind, label, score, rest = m_tuple
        cur_case = _CaseBlock(case_num=c_num, kind=kind, label=label, score=score)
        if rest:
            cur_case.bg_lines.append(rest)
        cases.append(cur_case)
        cur_q = None
        ans_includes_analysis = False
        analysis_seen_subqs = set()
        state = "CASE_BG"

    def handle_inline_subq_in_ans_line(rest_text: str, rest_char_start: int, line_end: int) -> bool:
        """Handle e.g. '【参考答案】【问题1】（5分）答案...' on a single line."""
        sub_line = _Line(
            idx=-1,
            start=rest_char_start,
            end=line_end,
            raw=text[rest_char_start:line_end],
            stripped=rest_text,
        )
        sm = _match_subq_header(sub_line)
        if sm is None:
            return False
        q_num, _, _, sub_rest, sub_start = sm
        new_ans = _SubAnswer(num=q_num, has_explicit_num=True)
        if sub_rest and sub_start >= 0:
            new_ans.start_char = sub_start
            new_ans.end_char = line_end
        if state == "GLOBAL_ANS" and cur_global_case is not None:
            cur_global_case.answers.append(new_ans)
        elif cur_case is not None:
            cur_case.inline_answers.append(new_ans)
        nonlocal cur_ans
        cur_ans = new_ans
        return True

    for i in range(first_case_idx, len(lines)):
        ln = lines[i]
        if _is_page_noise(ln.stripped):
            if state == "CASE_BG" and cur_case is not None and not ln.stripped:
                cur_case.bg_lines.append("")
            elif state == "CASE_Q" and cur_q is not None and not ln.stripped:
                cur_q.lines.append("")
            continue

        case_m = _match_case_header(ln)
        subq_m = _match_subq_header(ln)
        ans_m = _match_answer_header(ln)
        is_analysis = _match_analysis_header(ln)

        if state in ("GLOBAL_ANS", "GLOBAL_ANALYSIS"):
            if case_m is not None:
                close_ans()
                cur_global_case = _GlobalAnsCase(case_num=case_m[0])
                global_ans_cases.append(cur_global_case)
                analysis_seen_subqs = set()
                state = "GLOBAL_ANS"
                continue
            if ans_m is not None:
                close_ans()
                global_includes_analysis = global_includes_analysis or ans_m[0]
                state = "GLOBAL_ANS"
                if ans_m[1] and ans_m[2] >= 0:
                    if not handle_inline_subq_in_ans_line(ans_m[1], ans_m[2], ln.end):
                        if cur_global_case is not None:
                            cur_ans = _SubAnswer(
                                num=None,
                                has_explicit_num=False,
                                start_char=ans_m[2],
                                end_char=ln.end,
                            )
                            cur_global_case.answers.append(cur_ans)
                continue
            if is_analysis:
                close_ans()
                state = "GLOBAL_ANALYSIS"
                continue
            if subq_m is not None:
                q_num, _, _, rest_text, rest_start = subq_m
                if state == "GLOBAL_ANALYSIS":
                    already_ans = {
                        a.num
                        for a in (cur_global_case.answers if cur_global_case else [])
                        if a.has_explicit_num and a.num is not None
                    }
                    can_resume = (
                        cur_global_case is not None
                        and q_num not in already_ans
                        and q_num not in analysis_seen_subqs
                        and (global_includes_analysis or _lookahead_has_analysis_before_case(lines, i + 1))
                    )
                    if not can_resume:
                        analysis_seen_subqs.add(q_num)
                        continue
                    state = "GLOBAL_ANS"
                close_ans()
                if cur_global_case is not None:
                    cur_ans = _SubAnswer(num=q_num, has_explicit_num=True)
                    if rest_text and rest_start >= 0:
                        cur_ans.start_char = rest_start
                        cur_ans.end_char = ln.end
                    cur_global_case.answers.append(cur_ans)
                continue

            if state == "GLOBAL_ANS" and cur_global_case is not None:
                if cur_ans is None:
                    cur_ans = _SubAnswer(
                        num=None,
                        has_explicit_num=False,
                        start_char=ln.start,
                        end_char=ln.end,
                    )
                    cur_global_case.answers.append(cur_ans)
                else:
                    if cur_ans.start_char < 0:
                        cur_ans.start_char = ln.start
                    cur_ans.end_char = ln.end
            continue

        # Non-global states: PREAMBLE, CASE_BG, CASE_Q, CASE_ANS, CASE_ANALYSIS
        if case_m is not None:
            open_case(case_m)
            continue

        if ans_m is not None and cur_case is not None:
            close_ans()
            includes_ana, rest_text, rest_start = ans_m
            # Check if this starts a global answer section (next meaningful line is a case header)
            nxt = _next_meaningful_line(lines, i + 1)
            if not rest_text and nxt is not None and _match_case_header(nxt) is not None:
                global_includes_analysis = includes_ana
                cur_global_case = None
                analysis_seen_subqs = set()
                state = "GLOBAL_ANS"
                continue

            cur_case.has_answer_section = True
            ans_includes_analysis = includes_ana
            analysis_seen_subqs = set()
            state = "CASE_ANS"

            if rest_text and rest_start >= 0:
                if not handle_inline_subq_in_ans_line(rest_text, rest_start, ln.end):
                    # Unlabeled inline answer content on the same line
                    attached_idx = _single_unanswered_q_idx(cur_case)
                    cur_ans = _SubAnswer(
                        num=None,
                        has_explicit_num=False,
                        start_char=rest_start,
                        end_char=ln.end,
                        attached_q_idx=attached_idx,
                    )
                    cur_case.inline_answers.append(cur_ans)
            continue

        if is_analysis and cur_case is not None:
            close_ans()
            analysis_seen_subqs = set()
            state = "CASE_ANALYSIS"
            continue

        if subq_m is not None and cur_case is not None:
            q_num, label, score, rest_text, rest_start = subq_m

            if state in ("CASE_BG", "CASE_Q"):
                cur_q = _SubQuestion(num=q_num, label=label, score=score)
                header_text = f"【{label}】{score}" if score else f"【{label}】"
                cur_q.lines.append(f"{header_text} {rest_text}".strip() if rest_text else header_text)
                cur_case.questions.append(cur_q)
                state = "CASE_Q"
                continue

            if state == "CASE_ANS":
                close_ans()
                cur_ans = _SubAnswer(num=q_num, has_explicit_num=True)
                if rest_text and rest_start >= 0:
                    cur_ans.start_char = rest_start
                    cur_ans.end_char = ln.end
                cur_case.inline_answers.append(cur_ans)
                continue

            if state == "CASE_ANALYSIS":
                seen_q_nums = {q.num for q in cur_case.questions}
                # Layout 3: per-question inline answer + analysis, then next unseen sub-question
                last_ans = cur_case.inline_answers[-1] if cur_case.inline_answers else None
                if (
                    last_ans is not None
                    and not last_ans.has_explicit_num
                    and last_ans.attached_q_idx is not None
                    and q_num not in seen_q_nums
                ):
                    cur_q = _SubQuestion(num=q_num, label=label, score=score)
                    header_text = f"【{label}】{score}" if score else f"【{label}】"
                    cur_q.lines.append(f"{header_text} {rest_text}".strip() if rest_text else header_text)
                    cur_case.questions.append(cur_q)
                    state = "CASE_Q"
                    continue

                # Interleaved answer + analysis inside 【参考答案及解析】
                answered_nums = {
                    a.num for a in cur_case.inline_answers if a.has_explicit_num and a.num is not None
                }
                can_resume_ans = (
                    q_num in seen_q_nums
                    and q_num not in answered_nums
                    and q_num not in analysis_seen_subqs
                    and (ans_includes_analysis or _lookahead_has_analysis_before_case(lines, i + 1))
                )
                if can_resume_ans:
                    state = "CASE_ANS"
                    cur_ans = _SubAnswer(num=q_num, has_explicit_num=True)
                    if rest_text and rest_start >= 0:
                        cur_ans.start_char = rest_start
                        cur_ans.end_char = ln.end
                    cur_case.inline_answers.append(cur_ans)
                else:
                    analysis_seen_subqs.add(q_num)
                continue

        # Regular content line
        if state == "CASE_BG" and cur_case is not None:
            cur_case.bg_lines.append(ln.raw)
        elif state == "CASE_Q" and cur_q is not None:
            cur_q.lines.append(ln.raw)
        elif state == "CASE_ANS" and cur_case is not None:
            if cur_ans is None:
                attached_idx = _single_unanswered_q_idx(cur_case)
                cur_ans = _SubAnswer(
                    num=None,
                    has_explicit_num=False,
                    start_char=ln.start,
                    end_char=ln.end,
                    attached_q_idx=attached_idx,
                )
                cur_case.inline_answers.append(cur_ans)
            else:
                if cur_ans.start_char < 0:
                    cur_ans.start_char = ln.start
                cur_ans.end_char = ln.end

    # Guard against textbook narrative with "案例一" but no exam evidence at all
    has_exam_evidence = any(
        c.questions
        or c.has_answer_section
        or c.kind == "试题"
        or bool(c.score)
        or bool(_QUESTION_CUE_RE.search(_clean_joined_lines(c.bg_lines)))
        for c in cases
    ) or bool(global_ans_cases)

    if not has_exam_evidence:
        return [], False, -1

    # Resolve answers for each case strictly without guessing
    q_case_counts = Counter(c.case_num for c in cases)
    g_case_counts = Counter(gc.case_num for gc in global_ans_cases)
    g_case_map = {gc.case_num: gc for gc in global_ans_cases}

    items: list[dict] = []
    for case in cases:
        bg_text = _clean_joined_lines(case.bg_lines)

        if case.has_answer_section or case.inline_answers:
            ans_pool = case.inline_answers
        elif (
            global_ans_cases
            and q_case_counts[case.case_num] == 1
            and g_case_counts[case.case_num] == 1
        ):
            ans_pool = g_case_map[case.case_num].answers
        else:
            ans_pool = []

        if not case.questions:
            # Whole-case single essay question
            if not bg_text:
                continue
            header_prefix = f"{case.label}{case.score}" if case.score else case.label
            question_text = f"{header_prefix}\n{bg_text}"
            answer_text = ""
            if len(ans_pool) == 1 and not ans_pool[0].has_explicit_num:
                answer_text = _slice_answer(text, ans_pool[0].start_char, ans_pool[0].end_char)
            items.append(
                {
                    "title": case.label,
                    "question": question_text,
                    "answer": answer_text,
                }
            )
            continue

        # Sub-question matching with strict duplicate / missing guards
        q_num_counts = Counter(q.num for q in case.questions)
        labeled_answers = [a for a in ans_pool if a.has_explicit_num and a.num is not None]
        a_num_counts = Counter(a.num for a in labeled_answers)
        labeled_map = {a.num: a for a in labeled_answers}

        # Direct single-question attachments (Layout 3)
        attached_by_idx: dict[int, list[_SubAnswer]] = {}
        for a in ans_pool:
            if not a.has_explicit_num and a.attached_q_idx is not None:
                attached_by_idx.setdefault(a.attached_q_idx, []).append(a)

        for idx_q, subq in enumerate(case.questions):
            stem_text = _clean_joined_lines(subq.lines)
            if bg_text:
                question_text = f"{bg_text}\n\n{stem_text}" if stem_text else bg_text
            else:
                question_text = stem_text

            answer_text = ""
            if labeled_answers:
                if q_num_counts[subq.num] == 1 and a_num_counts[subq.num] == 1:
                    matched = labeled_map[subq.num]
                    answer_text = _slice_answer(text, matched.start_char, matched.end_char)
            elif len(case.questions) == 1 and len(ans_pool) == 1:
                answer_text = _slice_answer(text, ans_pool[0].start_char, ans_pool[0].end_char)
            elif idx_q in attached_by_idx and len(attached_by_idx[idx_q]) == 1 and q_num_counts[subq.num] == 1:
                matched = attached_by_idx[idx_q][0]
                answer_text = _slice_answer(text, matched.start_char, matched.end_char)

            items.append(
                {
                    "title": f"{case.label} · {subq.label}",
                    "question": question_text,
                    "answer": answer_text,
                }
            )

    return items, True, first_case_idx


def _single_unanswered_q_idx(case: _CaseBlock) -> int | None:
    """Return index of the sole unanswered sub-question right before an inline answer, else None."""
    if not case.questions:
        return None
    already_attached = {
        a.attached_q_idx for a in case.inline_answers if a.attached_q_idx is not None
    }
    unanswered = [i for i in range(len(case.questions)) if i not in already_attached]
    if len(unanswered) == 1:
        return unanswered[0]
    return None


def _extract_inline_tail_answer(line: _Line) -> tuple[str, int, int] | None:
    """Check if a question/option line ends with an inline answer like '... 答案：B'."""
    m = _INLINE_TAIL_ANS_RE.search(line.raw)
    if not m:
        return None
    before = line.raw[: m.start("prefix")].rstrip()
    if not before:
        return None
    ans_start = line.start + m.start("ans")
    ans_end = line.start + m.end("ans")
    return before, ans_start, ans_end


def _parse_global_numbered_answers(
    text: str,
    lines: list[_Line],
    start_idx: int,
) -> tuple[dict[tuple[str, int], list[tuple[int, int]]], bool]:
    """Parse a global answer section for numbered questions.

    Returns:
        (answers_by_key, has_section_scoping)
        where key is (section_num, q_num). section_num is "" when unscoped.
    """
    answers: dict[tuple[str, int], list[tuple[int, int]]] = {}
    cur_section = ""
    has_section_scoping = False
    cur_key: tuple[str, int] | None = None
    cur_start = -1
    cur_end = -1
    in_analysis = False

    def flush_cur() -> None:
        nonlocal cur_key, cur_start, cur_end
        if cur_key is not None:
            answers.setdefault(cur_key, []).append((cur_start, cur_end))
        cur_key = None
        cur_start = -1
        cur_end = -1

    for i in range(start_idx, len(lines)):
        ln = lines[i]
        if _is_page_noise(ln.stripped):
            continue

        sec_m = _SECTION_HEADER_RE.match(ln.stripped)
        if sec_m:
            flush_cur()
            cur_section = sec_m.group("num")
            has_section_scoping = True
            in_analysis = False
            continue

        if _match_analysis_header(ln):
            flush_cur()
            in_analysis = True
            continue

        # Compact range line: 1-5: ABCDA
        range_m = _RANGE_ANS_RE.match(ln.raw)
        if range_m:
            flush_cur()
            in_analysis = False
            r_start = int(range_m.group("start"))
            r_end = int(range_m.group("end"))
            letters = range_m.group("letters")
            if 0 < r_start <= r_end and len(letters) == (r_end - r_start + 1):
                base = ln.start + range_m.start("letters")
                for offset in range(len(letters)):
                    key = (cur_section, r_start + offset)
                    answers.setdefault(key, []).append((base + offset, base + offset + 1))
            continue

        # Multi-item compact answer line: 1. A  2. B  3. C
        compact_matches = list(_COMPACT_ANS_ITEM_RE.finditer(ln.raw))
        if len(compact_matches) >= 2:
            flush_cur()
            in_analysis = False
            for idx_m, cm in enumerate(compact_matches):
                n_str = cm.group("n1") or cm.group("n2")
                if not n_str:
                    continue
                q_num = int(n_str)
                val_start = ln.start + cm.end()
                val_end = (
                    ln.start + compact_matches[idx_m + 1].start()
                    if idx_m + 1 < len(compact_matches)
                    else ln.end
                )
                # Strip leading/trailing whitespace from span
                seg = text[val_start:val_end]
                if seg.strip():
                    lpad = len(seg) - len(seg.lstrip())
                    rpad = len(seg) - len(seg.rstrip())
                    answers.setdefault((cur_section, q_num), []).append(
                        (val_start + lpad, val_end - rpad)
                    )
                else:
                    answers.setdefault((cur_section, q_num), []).append((-1, -1))
            continue

        # Single numbered answer start: 1. ... / 第1题 ...
        nq = _match_numbered_q(ln)
        if nq is not None:
            q_num, rest_text, rest_offset = nq
            flush_cur()
            in_analysis = False
            cur_key = (cur_section, q_num)
            if rest_text and rest_offset >= 0:
                cur_start = rest_offset
                cur_end = ln.end
            else:
                cur_start = -1
                cur_end = -1
            continue

        # Continuation line of multiline answer
        if not in_analysis and cur_key is not None:
            if cur_start < 0:
                cur_start = ln.start
            cur_end = ln.end

    flush_cur()
    return answers, has_section_scoping


def _is_inline_answer_sublist_item(
    lines: list[_Line],
    idx: int,
    q_num: int,
    ans_sublist_num: int | None,
    has_answer_content: bool,
) -> bool:
    """Distinguish a numbered bullet inside a multiline inline answer from the next question."""
    nq = _match_numbered_q(lines[idx])
    if nq is None:
        return False
    cand_num, cand_rest, _ = nq

    # First line of an empty multiline answer starting at 1. is always answer content
    if not has_answer_content and cand_num == 1:
        return True

    # Continuing an existing answer sublist (1., 2., 3., ...)
    if ans_sublist_num is not None and cand_num == ans_sublist_num + 1:
        # Look ahead until next numbered line / analysis / section:
        # if this candidate has options or its own answer header right after it, it's a real question!
        for j in range(idx + 1, len(lines)):
            nxt = lines[j]
            if _is_page_noise(nxt.stripped):
                continue
            if _match_answer_header(nxt, allow_short_da=True) is not None:
                return False
            if _OPTION_LINE_RE.match(nxt.stripped):
                return False
            if _match_analysis_header(nxt) or _SECTION_HEADER_RE.match(nxt.stripped):
                return True
            nxt_q = _match_numbered_q(nxt)
            if nxt_q is not None:
                # If followed by cand_num + 1 (sublist continues) or by q_num + 1 (real next question)
                if nxt_q[0] == cand_num + 1 or nxt_q[0] == q_num + 1:
                    return True
                return False
        # Reached EOF without seeing an answer header or options
        if cand_num != q_num + 1 or cand_rest.endswith(("；", ";")):
            return True

    return False


def _parse_numbered_block(
    text: str,
    lines: list[_Line],
    start_idx: int = 0,
    end_idx: int | None = None,
) -> tuple[list[dict], dict]:
    """Parse plain numbered questions + inline or global answers.

    Returns (items, meta_dict).
    """
    sub_lines = lines[start_idx:end_idx] if end_idx is not None else lines[start_idx:]
    if not sub_lines:
        return [], {}

    items_raw: list[_NumberedItem] = []
    cur_item: _NumberedItem | None = None
    cur_section_num = ""
    cur_section_title = ""
    has_exam_sections = False
    has_global_answer_section = False
    has_inline_answers = False
    global_ans_start_idx: int | None = None

    state = "PREAMBLE"  # PREAMBLE | QUESTION | INLINE_ANS | ANALYSIS
    ans_sublist_num: int | None = None
    preamble_lines: list[str] = []

    for local_i, ln in enumerate(sub_lines):
        if _is_page_noise(ln.stripped):
            if state == "QUESTION" and cur_item is not None and not ln.stripped:
                cur_item.question_lines.append("")
            continue

        sec_m = _SECTION_HEADER_RE.match(ln.stripped)
        if sec_m:
            cur_section_num = sec_m.group("num")
            cur_section_title = ln.stripped
            has_exam_sections = True
            cur_item = None
            state = "PREAMBLE"
            ans_sublist_num = None
            continue

        # Check standalone global answer section header (when we already have questions and
        # the next meaningful line starts a numbered answer, range answer, or section header)
        ans_m = _match_answer_header(ln, allow_short_da=(cur_item is not None))
        if ans_m is not None and items_raw:
            _, rest_text, rest_offset = ans_m
            if not rest_text:
                nxt = _next_meaningful_line(sub_lines, local_i + 1)
                nxt_nq = _match_numbered_q(nxt) if nxt is not None else None
                known_q_nums = {it.num for it in items_raw}
                if nxt is not None and (
                    _RANGE_ANS_RE.match(nxt.raw) is not None
                    or len(_COMPACT_ANS_ITEM_RE.findall(nxt.raw)) >= 2
                    or _SECTION_HEADER_RE.match(nxt.stripped) is not None
                    or (
                        len(items_raw) >= 2
                        and not has_inline_answers
                        and nxt_nq is not None
                        and nxt_nq[0] in known_q_nums
                        and not any(it.has_inline_answer for it in items_raw)
                    )
                ):
                    has_global_answer_section = True
                    global_ans_start_idx = local_i + 1
                    break

            # Otherwise, inline answer for current question
            if cur_item is not None:
                has_inline_answers = True
                cur_item.has_inline_answer = True
                ans_sublist_num = None
                state = "INLINE_ANS"
                if rest_text and rest_offset >= 0:
                    ana_inline = _INLINE_TAIL_ANALYSIS_RE.search(text[rest_offset : ln.end])
                    cur_item.answer_start = rest_offset
                    cur_item.answer_end = rest_offset + ana_inline.start() if ana_inline else ln.end
                    if ana_inline:
                        state = "ANALYSIS"
                continue

        if _match_analysis_header(ln) and cur_item is not None:
            state = "ANALYSIS"
            ans_sublist_num = None
            continue

        nq = _match_numbered_q(ln)
        if nq is not None:
            q_num, rest_text, _ = nq
            # Avoid starting a fake question from a bare year like "2025. ..."
            if not items_raw and q_num >= 1900:
                preamble_lines.append(ln.stripped)
                continue

            if state == "INLINE_ANS" and cur_item is not None:
                if _is_inline_answer_sublist_item(
                    sub_lines,
                    local_i,
                    cur_item.num,
                    ans_sublist_num,
                    cur_item.answer_start >= 0,
                ):
                    if cur_item.answer_start < 0:
                        cur_item.answer_start = ln.start
                    cur_item.answer_end = ln.end
                    ans_sublist_num = q_num
                    continue

            cur_item = _NumberedItem(
                num=q_num,
                section_num=cur_section_num,
                section_title=cur_section_title,
            )
            tail = _extract_inline_tail_answer(ln)
            if tail is not None:
                q_part, a_start, a_end = tail
                cur_item.question_lines.append(q_part)
                cur_item.answer_start = a_start
                cur_item.answer_end = a_end
                cur_item.has_inline_answer = True
                has_inline_answers = True
            else:
                cur_item.question_lines.append(ln.raw)
            items_raw.append(cur_item)
            state = "QUESTION"
            ans_sublist_num = None
            continue

        # Regular content line
        if state == "PREAMBLE":
            preamble_lines.append(ln.stripped)
        elif state == "QUESTION" and cur_item is not None:
            if _OPTION_LINE_RE.match(ln.stripped):
                cur_item.has_options = True
            tail = _extract_inline_tail_answer(ln)
            if tail is not None and not cur_item.has_inline_answer:
                q_part, a_start, a_end = tail
                cur_item.question_lines.append(q_part)
                cur_item.answer_start = a_start
                cur_item.answer_end = a_end
                cur_item.has_inline_answer = True
                has_inline_answers = True
            else:
                cur_item.question_lines.append(ln.raw)
        elif state == "INLINE_ANS" and cur_item is not None:
            if cur_item.answer_start < 0:
                cur_item.answer_start = ln.start
            cur_item.answer_end = ln.end

    if not items_raw:
        return [], {}

    # Parse global answer section if present
    global_answers: dict[tuple[str, int], list[tuple[int, int]]] = {}
    has_section_scoping = False
    if has_global_answer_section and global_ans_start_idx is not None:
        global_answers, has_section_scoping = _parse_global_numbered_answers(
            text, sub_lines, global_ans_start_idx
        )

    # Strict duplicate/missing matching for global answers
    if has_section_scoping:
        q_key_counts = Counter((it.section_num, it.num) for it in items_raw)
    else:
        q_key_counts = Counter(("", it.num) for it in items_raw)

    # Check whether items look like real questions (material vs exam/bank gate)
    preamble_text = "\n".join(preamble_lines)
    header_has_exam = bool(_EXAM_DOC_HEADER_RE.search(preamble_text)) or any(
        bool(_EXAM_DOC_HEADER_RE.search(it.section_title)) for it in items_raw
    )
    header_has_bank = bool(_BANK_DOC_HEADER_RE.search(preamble_text))
    any_options = any(it.has_options for it in items_raw)

    # Also check conservative inline parenthesized answers like （B） when options exist and no explicit answers
    inline_paren_candidates: dict[int, str] = {}
    if not has_inline_answers and not has_global_answer_section:
        for idx_it, it in enumerate(items_raw):
            q_joined = _clean_joined_lines(it.question_lines)
            if not it.has_options and not re.search(r"判断|对错|是非", it.section_title):
                continue
            matches = list(_INLINE_PAREN_ANS_RE.finditer(q_joined))
            if len(matches) == 1:
                cand = matches[0].group("ans").strip()
                if cand and cand in text:
                    # If letter answer, require matching option letters to exist
                    if re.fullmatch(r"[A-F]{1,6}", cand) and not it.has_options:
                        continue
                    inline_paren_candidates[idx_it] = cand

    results: list[dict] = []
    answered_count = 0
    cue_count = 0
    has_score_in_q = False

    for idx_it, it in enumerate(items_raw):
        q_text = _clean_joined_lines(it.question_lines)
        if not q_text:
            continue
        if _QUESTION_CUE_RE.search(q_text):
            cue_count += 1
        if re.search(r"[（(]\s*\d+(?:\.\d+)?\s*分\s*[）)]", q_text):
            has_score_in_q = True

        answer_text = ""
        if it.has_inline_answer:
            answer_text = _slice_answer(text, it.answer_start, it.answer_end)
        elif has_global_answer_section:
            key = (it.section_num, it.num) if has_section_scoping else ("", it.num)
            if q_key_counts[key] == 1:
                spans = global_answers.get(key, [])
                if len(spans) == 1:
                    answer_text = _slice_answer(text, spans[0][0], spans[0][1])
        elif idx_it in inline_paren_candidates:
            answer_text = inline_paren_candidates[idx_it]

        if answer_text:
            answered_count += 1

        if it.section_title:
            sec_short = re.sub(r"[（(][^）)]*[）)]", "", it.section_title).strip()
            title = f"{sec_short} · 第{it.num}题"
        else:
            title = f"第{it.num}题"

        results.append(
            {
                "title": title[:120],
                "question": q_text,
                "answer": answer_text,
            }
        )

    if not results:
        return [], {}

    # Material vs Exam/Bank gate
    has_question_cues = cue_count >= max(1, (len(results) + 1) // 2)
    is_not_material = (
        answered_count > 0
        or has_inline_answers
        or has_global_answer_section
        or any_options
        or has_exam_sections
        or header_has_exam
        or header_has_bank
        or has_score_in_q
        or has_question_cues
    )
    if not is_not_material:
        return [], {}

    meta = {
        "answered_count": answered_count,
        "has_global_answer_section": has_global_answer_section,
        "has_inline_answers": has_inline_answers or bool(inline_paren_candidates),
        "has_exam_structure": has_exam_sections or header_has_exam or has_score_in_q,
        "has_bank_header": header_has_bank,
    }
    return results, meta


def _enforce_invariants(text: str, doc_type: str, items: list[dict]) -> dict:
    """Guarantee strict output schema and contiguous-substring answer invariant."""
    safe_type = doc_type if doc_type in _VALID_TYPES else "material"
    clean_items: list[dict] = []
    for raw in items:
        title = str(raw.get("title", "")).strip()
        question = str(raw.get("question", "")).strip()
        answer = str(raw.get("answer", "")).strip()
        if not question:
            continue
        if answer and answer not in text:
            answer = ""
        clean_items.append(
            {
                "title": title or "未命名题目",
                "question": question,
                "answer": answer,
            }
        )
    if not clean_items:
        return {"type": "material", "items": []}
    has_any_answer = any(bool(it["answer"]) for it in clean_items)
    if safe_type in ("exam_with_answers", "bank") and not has_any_answer:
        safe_type = "exam"
    return {"type": safe_type, "items": clean_items}


def analyze(text: str) -> dict:
    """Classify text and extract exam/bank items with exact substring answers."""
    if not isinstance(text, str) or not text.strip():
        return {"type": "material", "items": []}

    lines = _split_lines(text)

    # 1. Try multi-case exam structure (试题一...【问题1】...【参考答案】...试题二...)
    case_items, has_cases, first_case_idx = _parse_multi_case(text, lines)
    if has_cases and case_items:
        # Check if there are genuine numbered questions before the first case header
        prefix_items: list[dict] = []
        if first_case_idx > 0:
            p_items, p_meta = _parse_numbered_block(text, lines, 0, first_case_idx)
            if p_items and (
                p_meta.get("answered_count", 0) > 0
                or p_meta.get("has_exam_structure")
                or any(
                    _OPTION_LINE_RE.search(it["question"]) for it in p_items
                )
            ):
                prefix_items = p_items

        all_items = prefix_items + case_items
        has_any_answer = any(bool(it["answer"]) for it in all_items)
        doc_type = "exam_with_answers" if has_any_answer else "exam"
        return _enforce_invariants(text, doc_type, all_items)

    # 2. Try plain numbered questions + inline/global answers
    numbered_items, meta = _parse_numbered_block(text, lines)
    if numbered_items:
        answered_count = meta.get("answered_count", 0)
        if answered_count == 0:
            doc_type = "exam"
        elif meta.get("has_bank_header") and not meta.get("has_exam_structure"):
            doc_type = "bank"
        elif meta.get("has_exam_structure") or meta.get("has_global_answer_section"):
            doc_type = "exam_with_answers"
        else:
            doc_type = "bank"
        return _enforce_invariants(text, doc_type, numbered_items)

    return {"type": "material", "items": []}
