SECRET_G = "sk-synthetic-generate-0001"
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
