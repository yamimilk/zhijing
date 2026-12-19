SECRET_G = "sk-synthetic-generate-0001"


def test_material_routes_to_project_model(client, monkeypatch):
    pid = _project(client)
    root = f"/api/workspace/projects/{pid}"
    assert _put(client, pid, "generate", "deepseek", "writer", SECRET_G).is_success
    assert _put(client, pid, "review", "gemini", "checker", SECRET_G).is_success
    panel = client.get(root + "/learning").json()
    assert panel["reviewHost"] == "generativelanguage.googleapis.com"
    text = "申请必须在7日内提交。"
    doc = client.post(root + "/documents?filename=sample.txt", content=text.encode()).json()
    url = root + "/passages/" + doc["passages"][0]["id"] + "/generate"
    sent = []
    def fake(cfg, source):
        sent.append((cfg.model, cfg.key == SECRET_G, source))
        return [dict(answer="7日", contextBefore="在", keypointTitle="期限", reason="数字")]
    monkeypatch.setattr("apps.api.llm.suggest", fake)
    assert client.post(url, json={"confirmedHost":"invalid"}).status_code == 409
    result = client.post(url, json={"confirmedHost":panel["modelHost"]}).json()
    assert sent == [("writer", True, text)]
    assert result["created"][0]["answer"] == "7日"
    assert not result["created"][0]["publishable"]



SECRET_R = "sk-synthetic-review-0002"


def _project(client, title="合成项目"):
    r = client.post("/api/workspace/projects", json={"title": title})
    assert r.status_code in (200, 201), r.text
    body = r.json()
    return body["id"] if "id" in body else body["project"]["id"]


def _put(client, pid, role, provider, model, key):
    return client.put(
        f"/api/workspace/projects/{pid}/personal",
        json={"role": role, "provider": provider, "model": model, "apiKey": key},
    )


def test_personal_config_lifecycle(make_client):
    client = make_client("alice123")
    pid = _project(client)
    url = f"/api/workspace/projects/{pid}/personal"

    r = client.get(url)
    assert r.status_code == 200, r.text
    assert r.json() == {"generate": None, "review": None}

    r = _put(client, pid, "generate", "deepseek", "deepseek-chat", SECRET_G)
    assert r.status_code == 200, r.text
    expected = {"generate": {"provider": "deepseek", "model": "deepseek-chat", "configured": True}, "review": None}
    assert r.json() == expected
    assert SECRET_G not in r.text and SECRET_G not in client.get(url).text

    r = _put(client, pid, "review", "openai", "gpt-4o-mini", SECRET_R)
    assert r.status_code == 200, r.text
    expected = {
        "generate": {"provider": "deepseek", "model": "deepseek-chat", "configured": True},
        "review": {"provider": "openai", "model": "gpt-4o-mini", "configured": True},
    }
    assert r.json() == expected
    got = client.get(url)
    assert got.status_code == 200 and got.json() == expected
    assert SECRET_G not in r.text and SECRET_R not in r.text
    assert SECRET_G not in got.text and SECRET_R not in got.text

    # 生成与审核模型名必须不同
    r = _put(client, pid, "review", "gemini", "deepseek-chat", SECRET_R)
    assert r.status_code >= 400 and "error" in r.json()
    # 非法提供商
    r = _put(client, pid, "generate", "anthropic", "claude-synthetic", SECRET_G)
    assert r.status_code >= 400 and "error" in r.json()
    # 非法角色
    r = _put(client, pid, "other", "openai", "gpt-4o-mini", SECRET_R)
    assert r.status_code >= 400 and "error" in r.json()

    # 删除仅移除对应角色
    r = client.delete(f"{url}/generate")
    assert r.status_code in (200, 204), r.text
    assert client.get(url).json() == {
        "generate": None,
        "review": {"provider": "openai", "model": "gpt-4o-mini", "configured": True},
    }


def test_personal_isolation(make_client):
    alice = make_client("alice123")
    pid = _project(alice)
    assert _put(alice, pid, "generate", "deepseek", "deepseek-chat", SECRET_G).status_code == 200
    other_pid = _project(alice, "另一个合成项目")
    r = alice.get(f"/api/workspace/projects/{other_pid}/personal")
    assert r.status_code == 200 and r.json() == {"generate": None, "review": None}

    bob = make_client("bob456")
    url = f"/api/workspace/projects/{pid}/personal"
    r = bob.get(url)
    assert r.status_code >= 400 and "error" in r.json() and SECRET_G not in r.text
    r = _put(bob, pid, "generate", "openai", "gpt-4o-mini", SECRET_R)
    assert r.status_code >= 400 and "error" in r.json() and SECRET_G not in r.text


def test_mixed_models_and_rotation(client, monkeypatch):
    pid = _project(client)
    root = f"/api/workspace/projects/{pid}"
    monkeypatch.delenv("ZHIJING_LLM_API_KEY", raising=False)
    monkeypatch.setenv("ZHIJING_LLM_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("ZHIJING_LLM_MODEL", "deepseek-chat")
    assert _put(client, pid, "review", "deepseek", "deepseek-chat", SECRET_R).is_success
    assert client.get(root + "/learning").json()["reviewHost"] == "api.deepseek.com"
    monkeypatch.setenv("ZHIJING_LLM_API_KEY", SECRET_G)
    monkeypatch.setenv("ZHIJING_LLM_MODEL", "DeepSeek-CHAT")
    assert not client.get(root + "/learning").json()["reviewHost"]
    assert _put(client, pid, "generate", "openai", "writer", SECRET_G).is_success
    monkeypatch.setattr("apps.api.jobs.launch", lambda *args: None)
    assert client.post(root + "/documents?filename=sample.txt", content=b"Study for 7 days.").is_success
    assert client.post(root + "/learning/start", json={
        "kind": "generate", "confirmedHost": "api.openai.com"}).is_success
    assert client.delete(root + "/personal/generate").is_success
    assert client.get(root + "/learning").json()["jobs"][0]["status"] == "cancelled"
