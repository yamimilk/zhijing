import json
import re

import sqlalchemy as sa
from fastapi import Depends, HTTPException

from .llm import Settings
from .vault import seal, unseal

ENDPOINTS = {
    "deepseek": ("api.deepseek.com", "/chat/completions"),
    "openai": ("api.openai.com", "/v1/chat/completions"),
    "gemini": ("generativelanguage.googleapis.com", "/v1beta/openai/chat/completions"),
}
ROLES = ("generate", "review")


def read(c, uid, pid, lock=False):
    query = ("SELECT personal_models FROM users WHERE id=:u" if pid is None else
             "SELECT personal_models FROM user_projects WHERE user_id=:u AND id=:p AND NOT archived")
    result = c.scalar(sa.text(query + (" FOR UPDATE" if lock else "")), dict(u=uid, p=pid))
    if result is None:
        raise HTTPException(404, "未找到模型配置")
    return result


def resolve(c, uid, pid, role):
    slot = read(c, uid, pid).get(role)
    if slot is None:
        return None
    host, path = ENDPOINTS.get(slot.get("provider"), ("", ""))
    key = unseal(uid, pid, role, slot)
    return Settings(slot.get("model", ""), host, None if key and host else "个人密钥不可用，请检查服务器配置或重新填写",
                    True, path, 60, key)


def public(uid, pid, slots):
    return {r: dict(provider=s["provider"], model=s["model"], configured=bool(unseal(uid, pid, r, s)))
            if s else None for r in ROLES for s in [slots.get(r)]}


def invalidate(c, uid, pid):
    # Lock in project order and serialize with concurrent batch scheduling.
    ids = [pid] if pid else c.scalars(sa.text(
        "SELECT id FROM user_projects WHERE user_id=:u AND NOT archived ORDER BY id"), dict(u=uid)).all()
    if not ids:
        return
    c.execute(sa.text("""INSERT INTO learning_state(project_id)
        SELECT id FROM user_projects WHERE id=ANY(:ids) ORDER BY id ON CONFLICT DO NOTHING"""), dict(ids=ids))
    c.execute(sa.text("""SELECT project_id FROM learning_state WHERE project_id=ANY(:ids)
                         ORDER BY project_id FOR UPDATE"""), dict(ids=ids))
    c.execute(sa.text("""UPDATE learning_jobs SET status='cancelled', message='模型配置已变更，请重试'
              WHERE project_id=ANY(:ids) AND status IN ('queued','running')"""), dict(ids=ids))


def install(router, engine, require_user):
    def change(uid, pid, role, data=None):
        if role not in ROLES:
            raise HTTPException(400, "无效用途")
        with engine.begin() as c:
            slots = read(c, uid, pid, True)
            slots.pop(role, None)
            if data is not None:
                provider, model, key = (data.get(k) for k in ("provider", "model", "apiKey"))
                if (not isinstance(provider, str) or provider not in ENDPOINTS
                        or not isinstance(model, str) or not re.fullmatch(r"[a-zA-Z0-9._:/-]{1,128}", model)
                        or not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,4096}", key)
                        or key in (model, provider)):
                    raise HTTPException(400, "请检查提供商、模型名和密钥")
                if any(x["model"].casefold() == model.casefold() for x in slots.values()):
                    raise HTTPException(400, "生成和独立审核请使用不同模型")
                slot = dict(provider=provider, model=model)
                slot["sealed"] = seal(uid, pid, role, slot, key)
                slots[role] = slot
            invalidate(c, uid, pid)
            statement = ("UPDATE users SET personal_models=CAST(:s AS jsonb) WHERE id=:u" if pid is None else
                         "UPDATE user_projects SET personal_models=CAST(:s AS jsonb) WHERE id=:p AND user_id=:u")
            c.execute(sa.text(statement), dict(s=json.dumps(slots), u=uid, p=pid))
        return public(uid, pid, slots)

    def show(uid, pid):
        with engine.connect() as c:
            return public(uid, pid, read(c, uid, pid))

    @router.get("/personal")
    def account(user=Depends(require_user)):
        return show(user["id"], None)

    @router.put("/personal")
    def save_account(data: dict, user=Depends(require_user)):
        return change(user["id"], None, data.get("role"), data)

    @router.delete("/personal/{role}")
    def remove_account(role: str, user=Depends(require_user)):
        return change(user["id"], None, role)

    base = "/projects/{pid}/personal"

    @router.get(base)
    def get(pid: str, user=Depends(require_user)):
        return show(user["id"], pid)

    @router.put(base)
    def save(pid: str, data: dict, user=Depends(require_user)):
        return change(user["id"], pid, data.get("role"), data)

    @router.delete(base + "/{role}")
    def remove(pid: str, role: str, user=Depends(require_user)):
        return change(user["id"], pid, role)
