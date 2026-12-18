import pytest

ANSWER_URL = "/api/projects/p0/questions/p0c0q0/answer"
STAR_URL = "/api/projects/p0/questions/p0c0q0/star"


def _project(client, project_id="p0"):
    resp = client.get(f"/api/projects/{project_id}")
    assert resp.status_code == 200
    return resp.json()


def _question(client, project_id="p0", question_id="p0c0q0"):
    questions = _project(client, project_id)["questions"]
    return next(q for q in questions if q["id"] == question_id)


def _assert_error(resp, status):
    assert resp.status_code == status
    body = resp.json()
    assert isinstance(body, dict)
    assert isinstance(body.get("error"), str)


def test_projects_list_contract(client):
    resp = client.get("/api/projects")
    assert resp.status_code == 200
    projects = resp.json()
    assert isinstance(projects, list)
    required = {"id", "title", "total", "done", "wrong", "star"}
    for project in projects:
        assert isinstance(project, dict) and required <= project.keys()
        assert isinstance(project["id"], str)
        assert isinstance(project["title"], str)
        for key in ("total", "done", "wrong", "star"):
            assert isinstance(project[key], int) and not isinstance(project[key], bool)
            assert project[key] >= 0

    assert {"p0", "p1"} <= {project["id"] for project in projects}


def test_project_detail_contract(client):
    detail = _project(client, "p0")
    assert detail["id"] == "p0"
    assert isinstance(detail["title"], str)
    assert isinstance(detail["chapters"], list)
    for chapter in detail["chapters"]:
        assert isinstance(chapter, dict)
        assert isinstance(chapter["id"], str)
        assert isinstance(chapter["title"], str)
    chapter_ids = {chapter["id"] for chapter in detail["chapters"]}
    assert isinstance(detail["questions"], list)
    for question in detail["questions"]:
        assert isinstance(question, dict)
        for key in ("id", "chapterId", "before", "after", "done", "wrong", "star"):
            assert key in question
        assert isinstance(question["id"], str)
        assert isinstance(question["chapterId"], str)
        assert question["chapterId"] in chapter_ids
        assert isinstance(question["before"], str)
        assert isinstance(question["after"], str)
        assert isinstance(question["done"], bool)
        assert isinstance(question["wrong"], bool)
        assert isinstance(question["star"], bool)
    assert "p0c0q0" in {question["id"] for question in detail["questions"]}


def test_answer_contract(client):
    resp = client.post(ANSWER_URL, json={"answer": ""})
    assert resp.status_code == 200
    body = resp.json()
    assert body.get("correct") is False
    for key in ("answer", "source", "location"):
        assert isinstance(body.get(key), str)
    correct_answer = body["answer"]
    assert correct_answer

    resp = client.post(ANSWER_URL, json={"answer": correct_answer})
    assert resp.status_code == 200
    body = resp.json()
    assert body.get("correct") is True
    for key in ("answer", "source", "location"):
        assert isinstance(body.get(key), str)


def test_star_contract(client):
    original = _question(client)["star"]
    target = not original

    resp = client.put(STAR_URL, json={"star": target})
    assert resp.status_code == 200
    assert resp.json().get("star") is target
    assert _question(client)["star"] is target

    resp = client.put(STAR_URL, json={"star": original})
    assert resp.status_code == 200
    assert resp.json().get("star") is original
    assert _question(client)["star"] is original


@pytest.mark.parametrize("bad_star", ["true", "false", "yes", "1", 1, 0, None, []])
def test_star_rejects_non_boolean(client, bad_star):
    original = _question(client)["star"]
    _assert_error(client.put(STAR_URL, json={"star": bad_star}), 400)
    assert _question(client)["star"] == original


def test_answer_rejects_wrong_type_and_bad_json_without_writing(client):
    before_project = _project(client)
    before_question = _question(client)

    for payload in ({"answer": 123}, {"answer": ["A"]}, {"answer": None}):
        _assert_error(client.post(ANSWER_URL, json=payload), 400)

    _assert_error(
        client.post(
            ANSWER_URL,
            content="{not valid json",
            headers={"Content-Type": "application/json"},
        ),
        400,
    )

    assert _project(client) == before_project
    assert _question(client) == before_question


def test_cross_project_question_returns_404(client):
    before = _question(client)
    _assert_error(
        client.post("/api/projects/p1/questions/p0c0q0/answer", json={"answer": ""}),
        404,
    )
    _assert_error(
        client.put("/api/projects/p1/questions/p0c0q0/star", json={"star": True}),
        404,
    )
    assert _question(client) == before
