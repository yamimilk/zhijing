import base64
import secrets

from apps.api.vault import seal, unseal


def test_credential_context(monkeypatch):
    monkeypatch.setenv("ZHIJING_VAULT_KEY", base64.b64encode(secrets.token_bytes(32)).decode())
    slot = dict(provider="deepseek", model="writer")
    args = ("a", "p", "generate")
    key = "synthetic-key"
    slot["sealed"] = seal(*args, slot, key)
    assert slot["sealed"] != seal(*args, slot, key)
    assert unseal(*args, slot) == key
    for altered in [("b", "p", "generate"), ("a", None, "generate"), ("a", "q", "generate"),
                    ("a", "p", "review")]:
        assert not unseal(*altered, slot)
    for change in [dict(provider="openai"), dict(model="reader"), dict(sealed=slot["sealed"][1:])]:
        assert not unseal(*args, slot | change)
    monkeypatch.setenv("ZHIJING_VAULT_KEY", base64.b64encode(secrets.token_bytes(32)).decode())
    assert not unseal(*args, slot)


def test_ciphertext_roundtrip_and_lost_key(client, engine, monkeypatch):
    import sqlalchemy as sa
    from apps.api.personal import resolve
    secret = "synthetic-not-a-real-token"
    data = dict(role="generate", provider="openai", model="writer", apiKey=secret)
    url = "/api/workspace/personal"
    assert client.put(url, json=data).status_code == 200
    with engine.connect() as c:
        uid, slots = c.execute(sa.text("SELECT id, personal_models FROM users")).one()
        assert "sealed" in slots["generate"] and secret not in str(slots)
        assert resolve(c, uid, None, "generate").key == secret
        monkeypatch.delenv("ZHIJING_VAULT_KEY")
        assert not resolve(c, uid, None, "generate").key
    assert not client.get(url).json()["generate"]["configured"]
    assert client.put(url, json=data).status_code == 503
