from apps.api.exam import analyze

ALLOWED_TYPES = {"material", "exam", "exam_with_answers", "bank"}


def _assert_contract(text, result):
    """校验 analyze 返回结构及“答案必须是原文连续子串”的硬约束。"""
    assert isinstance(result, dict), result
    assert result.get("type") in ALLOWED_TYPES, result
    items = result.get("items")
    assert isinstance(items, list), result

    for item in items:
        assert isinstance(item, dict), item
        assert {"title", "question", "answer"} <= set(item), item
        for key in ("title", "question", "answer"):
            assert isinstance(item[key], str), (key, item)
        assert item["question"].strip(), item
        answer = item["answer"]
        if answer:
            assert answer.strip(), item
            assert answer in text, f"answer 不是原文连续子串: {answer!r}"
    return items


def test_plain_material_has_no_questions():
    text = (
        "社区治理材料\n\n"
        "某街道通过议事协商解决停车难问题，居民满意度明显提升。"
    )
    result = analyze(text)
    items = _assert_contract(text, result)
    assert result["type"] == "material"
    assert all(item["answer"] == "" for item in items)


def test_multicase_exam_without_answers():
    text = """试题一（20分）
某市推进老旧小区改造，居民意见分歧较大。
【问题1】（5分）
请概括居民的主要诉求。
【问题2】（10分）
结合材料提出改进建议。
试题二（30分）
某区推行数字政务，线上办件比例持续上升。
【问题1】（10分）
分析数字政务对基层治理的作用。
"""
    result = analyze(text)
    items = _assert_contract(text, result)
    assert result["type"] == "exam"
    assert len(items) == 3
    assert all(item["answer"] == "" for item in items)

    assert "试题一" in items[0]["title"]
    assert "老旧小区改造" in items[0]["question"]
    assert "居民意见分歧较大" in items[0]["question"]
    assert "请概括居民的主要诉求" in items[0]["question"]

    assert "试题一" in items[1]["title"]
    assert "老旧小区改造" in items[1]["question"]
    assert "结合材料提出改进建议" in items[1]["question"]

    assert "试题二" in items[2]["title"]
    assert "数字政务" in items[2]["question"]
    assert "分析数字政务对基层治理的作用" in items[2]["question"]


def test_multicase_exam_answers_are_matched_within_each_case():
    text = """试题一（20分）
背景：某市推动政务服务“一网通办”，群众满意度提升。
【问题1】（5分）
概括该市的主要做法。
【问题2】（10分）
说明“一网通办”的意义。
【参考答案】
【问题1】（5分）
整合部门事项，推行线上办理。
【问题2】（10分）
减少群众跑动次数，提升服务效率。
【解析】
本题考查政府职能转变与政务服务优化。
试题二（30分）
背景：某县发展特色产业，带动农户增收。
【问题1】（10分）
分析特色产业对乡村振兴的作用。
【参考答案】
【问题1】（10分）
促进农民增收，带动就业。
"""
    result = analyze(text)
    items = _assert_contract(text, result)
    assert result["type"] == "exam_with_answers"
    assert len(items) == 3

    assert "试题一" in items[0]["title"]
    assert "一网通办" in items[0]["question"]
    assert "概括该市的主要做法" in items[0]["question"]
    assert items[0]["answer"] == "整合部门事项，推行线上办理。"

    assert "试题一" in items[1]["title"]
    assert "一网通办" in items[1]["question"]
    assert "说明“一网通办”的意义" in items[1]["question"]
    assert items[1]["answer"] == "减少群众跑动次数，提升服务效率。"

    assert "试题二" in items[2]["title"]
    assert "特色产业" in items[2]["question"]
    assert "分析特色产业对乡村振兴的作用" in items[2]["question"]
    assert items[2]["answer"] == "促进农民增收，带动就业。"

    # 解析不得混入答案，答案也不得留在题干中。
    assert all("本题考查政府职能转变" not in item["answer"] for item in items)
    for item in items:
        assert item["answer"] not in item["question"]


def test_duplicate_answer_number_is_not_guessed():
    text = """试题一（20分）
背景：某地推进垃圾分类。
【问题1】（5分）
概括主要做法。
【问题2】（5分）
提出改进建议。
【参考答案】
【问题1】（5分）
设置分类投放点。
【问题1】（5分）
开展宣传教育活动。
【问题2】（5分）
完善督导考核机制。
"""
    result = analyze(text)
    items = _assert_contract(text, result)
    assert len(items) == 2
    assert "概括主要做法" in items[0]["question"]
    assert "提出改进建议" in items[1]["question"]
    # 问题1对应两个不同答案，无法确定，不能任选其一。
    assert items[0]["answer"] == ""
    assert items[1]["answer"] == "完善督导考核机制。"


def test_duplicate_question_number_is_not_guessed():
    text = """试题一（10分）
背景：某企业推进数字化转型。
【问题1】（5分）
第一处编号的题干。
【问题1】（5分）
重复编号的题干。
【参考答案】
【问题1】（5分）
唯一给出的答案。
"""
    result = analyze(text)
    items = _assert_contract(text, result)
    assert len(items) == 2
    assert "第一处编号的题干" in items[0]["question"]
    assert "重复编号的题干" in items[1]["question"]
    # 题干编号重复，无法确定答案归属，两道题都不能猜。
    assert items[0]["answer"] == ""
    assert items[1]["answer"] == ""


def test_missing_answer_is_empty():
    text = """试题一（15分）
背景：某社区开展志愿服务。
【问题1】（5分）
说明志愿服务的作用。
【问题2】（10分）
提出志愿服务激励机制。
【参考答案】
【问题1】（5分）
凝聚社区力量，提升居民参与度。
"""
    result = analyze(text)
    items = _assert_contract(text, result)
    assert len(items) == 2
    assert "说明志愿服务的作用" in items[0]["question"]
    assert items[0]["answer"] == "凝聚社区力量，提升居民参与度。"
    assert "提出志愿服务激励机制" in items[1]["question"]
    assert items[1]["answer"] == ""


def test_cross_page_content_is_merged():
    text = (
        "试题一（20分）\n"
        "某市推进城市更新，第一页背景内容\n"
        "\f\n"
        "第 2 页 共 2 页\n"
        "在第二页继续的背景内容。\n"
        "【问题1】（10分）\n"
        "第一页题干前半部分\n"
        "\f\n"
        "第 3 页 共 3 页\n"
        "题干后半部分。\n"
        "【参考答案】\n"
        "【问题1】（10分）\n"
        "参考答案完整。\n"
    )
    result = analyze(text)
    items = _assert_contract(text, result)
    assert result["type"] == "exam_with_answers"
    assert len(items) == 1
    question = items[0]["question"]
    assert "第一页背景内容" in question
    assert "在第二页继续的背景内容" in question
    assert "第一页题干前半部分" in question
    assert "题干后半部分" in question
    assert items[0]["answer"] == "参考答案完整。"


def test_numbered_questions_with_answers_are_bank():
    text = (
        "1. 简述违约责任的主要承担方式。\n"
        "答案：继续履行、采取补救措施或者赔偿损失。\n"
        "2. 简述合同解除的法定情形。\n"
        "答案：因不可抗力致使不能实现合同目的等。\n"
    )
    result = analyze(text)
    items = _assert_contract(text, result)
    assert result["type"] == "bank"
    assert len(items) == 2
    assert "简述违约责任的主要承担方式" in items[0]["question"]
    assert items[0]["answer"] == "继续履行、采取补救措施或者赔偿损失。"
    assert "简述合同解除的法定情形" in items[1]["question"]
    assert items[1]["answer"] == "因不可抗力致使不能实现合同目的等。"
    assert items[0]["answer"] not in items[0]["question"]
    assert items[1]["answer"] not in items[1]["question"]


def test_numbered_questions_without_answers_are_exam():
    text = (
        "1. 简述违约责任的主要承担方式。\n"
        "2. 简述合同解除的法定情形。\n"
    )
    result = analyze(text)
    items = _assert_contract(text, result)
    assert result["type"] == "exam"
    assert len(items) == 2
    assert "简述违约责任的主要承担方式" in items[0]["question"]
    assert "简述合同解除的法定情形" in items[1]["question"]
    assert all(item["answer"] == "" for item in items)


def test_exam_import_roundtrip(make_client, monkeypatch):
    client = make_client("paper_owner")
    other = make_client("paper_other")
    base = "/api/workspace/projects"
    pid = client.post(base, json={"title": "植物学"}).json()["id"]
    root = f"{base}/{pid}"
    data = "1. 植物主要在哪里进行光合作用？\n答案：叶绿体。\n2. 根毛有什么功能？\n答案：吸收水分。"
    doc = client.post(root + "/documents?filename=test.txt", content=data.encode()).json()["document"]
    url = root + "/documents/" + doc["id"] + "/exam"
    assert other.get(url).status_code == 404
    preview = client.get(url).json()
    assert preview["type"] == "bank" and not preview["imported"]
    assert client.post(url + "?version=2").status_code == 409
    assert client.post(url + "?version=1").json() == {"count": 2}
    assert client.post(url + "?version=1").status_code == 409
    assert client.get(url).json()["imported"]
    assert client.get(root).json()["project"]["counts"]["pending_review"] == 2

    import time
    for role, model in (("LLM", "writer"), ("REVIEW", "checker")):
        monkeypatch.setenv(f"ZHIJING_{role}_MODEL", model)
        monkeypatch.setenv(f"ZHIJING_{role}_BASE_URL", "http://localhost:12345")
    monkeypatch.setattr("apps.api.llm.complete", lambda *_: dict(passed=True, reason="合成审核"))
    q = client.get(root).json()["questions"][0]
    key = q["id"]
    transition = root + f"/questions/{key}/transition"
    assert client.post(transition, json={"action": "approve"}).status_code == 400
    panel = root + "/learning"
    assert client.post(panel + "/start", json={
        "kind": "review", "confirmedHost": "localhost:12345"}).is_success
    for _ in range(100):
        state = client.get(panel).json()["jobs"][0]["status"]
        if state not in ("queued", "running"):
            break
        time.sleep(.03)
    assert state == "completed"
    assert client.post(transition, json={"action": "approve"}).is_success
    practice = f"/api/projects/{pid}"
    assert client.get(practice).json()["questions"][0]["kind"] == "short"
    result = client.post(practice + f"/questions/{key}/answer", json={"answer": q["answer"]})
    assert result.json()["correct"]
