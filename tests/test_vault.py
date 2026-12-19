SECRET_PRESET = "sk-synthetic-vault-preset-0001"
SECRET_ACCOUNT_G = "sk-synthetic-vault-account-gen-0002"
SECRET_ACCOUNT_R = "sk-synthetic-vault-account-rev-0003"
SECRET_PROJECT_G = "sk-synthetic-vault-project-gen-0004"
ACCOUNT_URL = "/api/workspace/personal"


def _project(client, title="合成金库项目"):
    r = client.post("/api/workspace/projects", json={"title": title})
    assert r.status_code in (200, 201), r.text
    body = r.json()
    return body["id"] if "id" in body else body["project"]["id"]


def _account_put(client, role, provider, model, key):
    return client.put(
        ACCOUNT_URL,
        json={"role": role, "provider": provider, "model": model, "apiKey": key},
    )


def _project_put(client, pid, role, provider, model, key):
    return client.put(
        f"/api/workspace/projects/{pid}/personal",
        json={"role": role, "provider": provider, "model": model, "apiKey": key},
    )


def _use_preset(monkeypatch):
    monkeypatch.setenv("ZHIJING_LLM_API_KEY", SECRET_PRESET)
    monkeypatch.setenv("ZHIJING_LLM_BASE_URL", "https://preset.example")
    monkeypatch.setenv("ZHIJING_LLM_MODEL", "preset-model")


def _passage(client, pid, text="申请必须在7日内提交。"):
    doc = client.post(
        f"/api/workspace/projects/{pid}/documents?filename=sample.txt",
        content=text.encode(),
    )
    assert doc.status_code in (200, 201), doc.text
    body = doc.json()
    passages = body.get("passages") or body.get("document", {}).get("passages")
    assert passages, doc.text
    return passages[0]["id"]


def test_account_config_lifecycle_and_no_echo(make_client):
    client = make_client("vault_alice")
    r = client.get(ACCOUNT_URL)
    assert r.status_code == 200, r.text
    assert r.json() == {"generate": None, "review": None}
    assert SECRET_ACCOUNT_G not in r.text and SECRET_ACCOUNT_R not in r.text

    r = _account_put(client, "generate", "deepseek", "vault-gen-model", SECRET_ACCOUNT_G)
    assert r.status_code == 200, r.text
    expected = {
        "generate": {"provider": "deepseek", "model": "vault-gen-model", "configured": True},
        "review": None,
    }
    assert r.json() == expected
    assert SECRET_ACCOUNT_G not in r.text

    r = _account_put(client, "review", "openai", "vault-rev-model", SECRET_ACCOUNT_R)
    assert r.status_code == 200, r.text
    expected = {
        "generate": {"provider": "deepseek", "model": "vault-gen-model", "configured": True},
        "review": {"provider": "openai", "model": "vault-rev-model", "configured": True},
    }
    assert r.json() == expected
    assert SECRET_ACCOUNT_G not in r.text and SECRET_ACCOUNT_R not in r.text

    got = client.get(ACCOUNT_URL)
    assert got.status_code == 200 and got.json() == expected
    assert SECRET_ACCOUNT_G not in got.text and SECRET_ACCOUNT_R not in got.text

    r = client.delete(f"{ACCOUNT_URL}/generate")
    assert r.status_code in (200, 204), r.text
    assert SECRET_ACCOUNT_G not in r.text and SECRET_ACCOUNT_R not in r.text
    after = client.get(ACCOUNT_URL)
    assert after.status_code == 200
    assert after.json() == {
        "generate": None,
        "review": {"provider": "openai", "model": "vault-rev-model", "configured": True},
    }
    assert SECRET_ACCOUNT_G not in after.text and SECRET_ACCOUNT_R not in after.text

    r = client.delete(f"{ACCOUNT_URL}/review")
    assert r.status_code in (200, 204), r.text
    assert SECRET_ACCOUNT_R not in r.text
    assert client.get(ACCOUNT_URL).json() == {"generate": None, "review": None}


def test_priority_project_over_account_over_preset(client, monkeypatch):
    _use_preset(monkeypatch)
    pid = _project(client)
    root = f"/api/workspace/projects/{pid}"
    status_url = "/api/workspace/llm/status"

    assert client.get(ACCOUNT_URL).json() == {"generate": None, "review": None}
    status = client.get(status_url, params={"pid": pid})
    assert status.status_code == 200, status.text
    assert status.json()["model"] == "preset-model"
    assert status.json()["host"] == "preset.example"
    assert client.get(root + "/learning").json()["modelHost"] == "preset.example"

    account = _account_put(client, "generate", "openai", "vault-account-model", SECRET_ACCOUNT_G)
    assert account.status_code == 200, account.text
    assert client.get(f"{root}/personal").json() == {"generate": None, "review": None}
    status = client.get(status_url, params={"pid": pid})
    assert status.status_code == 200, status.text
    assert status.json()["model"] == "vault-account-model"
    assert status.json()["host"] == "api.openai.com"
    assert client.get(root + "/learning").json()["modelHost"] == "api.openai.com"

    project = _project_put(client, pid, "generate", "deepseek", "vault-project-model", SECRET_PROJECT_G)
    assert project.status_code == 200, project.text
    status = client.get(status_url, params={"pid": pid})
    assert status.status_code == 200, status.text
    assert status.json()["model"] == "vault-project-model"
    assert status.json()["host"] == "api.deepseek.com"
    assert client.get(root + "/learning").json()["modelHost"] == "api.deepseek.com"

    assert client.delete(f"{root}/personal/generate").status_code in (200, 204)
    status = client.get(status_url, params={"pid": pid})
    assert status.status_code == 200, status.text
    assert status.json()["model"] == "vault-account-model"
    assert status.json()["host"] == "api.openai.com"
    assert client.get(root + "/learning").json()["modelHost"] == "api.openai.com"

    assert client.delete(f"{ACCOUNT_URL}/generate").status_code in (200, 204)
    status = client.get(status_url, params={"pid": pid})
    assert status.status_code == 200, status.text
    assert status.json()["model"] == "preset-model"
    assert status.json()["host"] == "preset.example"
    assert client.get(root + "/learning").json()["modelHost"] == "preset.example"


def test_account_isolation_between_users(make_client, monkeypatch):
    _use_preset(monkeypatch)
    alice = make_client("vault_alice_iso")
    bob = make_client("vault_bob_iso")

    r = _account_put(alice, "generate", "openai", "vault-alice-model", SECRET_ACCOUNT_G)
    assert r.status_code == 200, r.text
    assert alice.get(ACCOUNT_URL).json() == {
        "generate": {"provider": "openai", "model": "vault-alice-model", "configured": True},
        "review": None,
    }

    got = bob.get(ACCOUNT_URL)
    assert got.status_code == 200, got.text
    assert got.json() == {"generate": None, "review": None}
    assert SECRET_ACCOUNT_G not in got.text

    alice_pid = _project(alice, "甲的项目")
    bob_pid = _project(bob, "乙的项目")
    assert alice.get(f"/api/workspace/projects/{alice_pid}/learning").json()["modelHost"] == "api.openai.com"
    assert bob.get(f"/api/workspace/projects/{bob_pid}/learning").json()["modelHost"] == "preset.example"

    r = _account_put(bob, "review", "gemini", "vault-bob-model", SECRET_ACCOUNT_R)
    assert r.status_code == 200, r.text
    assert bob.get(ACCOUNT_URL).json() == {
        "generate": None,
        "review": {"provider": "gemini", "model": "vault-bob-model", "configured": True},
    }
    alice_got = alice.get(ACCOUNT_URL)
    assert alice_got.json() == {
        "generate": {"provider": "openai", "model": "vault-alice-model", "configured": True},
        "review": None,
    }
    assert SECRET_ACCOUNT_R not in alice_got.text
    assert SECRET_ACCOUNT_G not in bob.get(ACCOUNT_URL).text


def test_generate_uses_account_key_then_falls_back_after_delete(client, monkeypatch):
    _use_preset(monkeypatch)
    assert _account_put(client, "generate", "openai", "vault-writer", SECRET_ACCOUNT_G).status_code == 200
    pid = _project(client)
    root = f"/api/workspace/projects/{pid}"
    text = "申请必须在7日内提交。"
    sid = _passage(client, pid, text)
    panel = client.get(root + "/learning").json()
    assert panel["modelHost"] == "api.openai.com"

    sent = []

    def fake(cfg, source):
        sent.append((cfg.model, cfg.key, cfg.host, source))
        return [dict(answer="7日", contextBefore="在", keypointTitle="期限", reason="数字")]

    monkeypatch.setattr("apps.api.llm.suggest", fake)
    url = f"{root}/passages/{sid}/generate"
    r = client.post(url, json={"confirmedHost": panel["modelHost"]})
    assert r.status_code == 200, r.text
    assert sent == [("vault-writer", SECRET_ACCOUNT_G, "api.openai.com", text)]
    assert r.json()["created"][0]["answer"] == "7日"
    assert SECRET_ACCOUNT_G not in r.text

    r = client.delete(f"{ACCOUNT_URL}/generate")
    assert r.status_code in (200, 204), r.text
    assert SECRET_ACCOUNT_G not in r.text

    pid2 = _project(client, "删除后回落项目")
    root2 = f"/api/workspace/projects/{pid2}"
    sid2 = _passage(client, pid2, text)
    panel2 = client.get(root2 + "/learning").json()
    assert panel2["modelHost"] == "preset.example"
    r = client.post(f"{root2}/passages/{sid2}/generate", json={"confirmedHost": panel2["modelHost"]})
    assert r.status_code == 200, r.text
    assert sent[-1] == ("preset-model", SECRET_PRESET, "preset.example", text)
    assert r.json()["created"][0]["answer"] == "7日"
    assert SECRET_PRESET not in r.text
