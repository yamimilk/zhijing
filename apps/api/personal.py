import json
import os
import re
from uuid import uuid4

import sqlalchemy as sa
from fastapi import Depends, HTTPException

from .llm import Settings

ENDPOINTS = {
    "deepseek": ("api.deepseek.com", "/chat/completions"),
    "openai": ("api.openai.com", "/v1/chat/completions"),
    "gemini": ("generativelanguage.googleapis.com", "/v1beta/openai/chat/completions"),
}
ROLES = ("generate", "review")


def read(c, uid, pid, lock=False):
    query = "SELECT personal_models FROM user_projects WHERE user_id=:u AND id=:p AND NOT archived"
    result = c.scalar(sa.text(query + (" FOR UPDATE" if lock else "")), dict(u=uid, p=pid))
    if result is None:
        raise HTTPException(404, "个人项目不存在")
    return result


def resolve(c, uid, pid, role):
    slot = read(c, uid, pid).get(role)
    if not slot:
        return None
    host, path = ENDPOINTS[slot["provider"]]
    key = os.environ.get(slot["ref"], "")
    return Settings(slot["model"], host, None if key else "请重新填写个人模型密钥", True, path, 60, key)


def public(slots):
    return {role: dict(provider=s["provider"], model=s["model"],
                       configured=bool(os.getenv(s["ref"]))) if s else None
            for role in ROLES for s in [slots.get(role)]}


def install(router, engine, require_user):
    base = "/projects/{pid}/personal"

    @router.get(base)
    def get(pid: str, user=Depends(require_user)):
        with engine.connect() as c:
            return public(read(c, user["id"], pid))

    def change(uid, pid, role, data=None):
        if role not in ROLES:
            raise HTTPException(400, "无效用途")
        new_ref = None
        try:
            with engine.begin() as c:
                slots = read(c, uid, pid, True)
                # Serialize with scheduling and retries, including the first job.
                c.execute(sa.text("INSERT INTO learning_state(project_id) VALUES (:p) ON CONFLICT DO NOTHING"),
                          dict(p=pid))
                c.execute(sa.text("SELECT project_id FROM learning_state WHERE project_id=:p FOR UPDATE"),
                          dict(p=pid))
                c.execute(sa.text("""UPDATE learning_jobs SET status='cancelled', message='模型配置已变更，请重试'
                          WHERE project_id=:p AND status IN ('queued','running')"""), dict(p=pid))
                old = slots.pop(role, None)
                if data is not None:
                    provider, model, key = (data.get(k) for k in ("provider", "model", "apiKey"))
                    if (not isinstance(provider, str) or provider not in ENDPOINTS
                            or not isinstance(model, str) or not re.fullmatch(r"[a-zA-Z0-9._:/-]{1,128}", model)
                            or not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,4096}", key)
                            or key in (model, provider)):
                        raise HTTPException(400, "请检查提供商、模型名和密钥")
                    if any(x["model"].casefold() == model.casefold() for x in slots.values()):
                        raise HTTPException(400, "生成和独立审核请使用不同模型")
                    new_ref = "ZHIJING_PRIVATE_" + uuid4().hex
                    os.environ[new_ref] = key
                    slots[role] = dict(provider=provider, model=model, ref=new_ref)
                c.execute(sa.text("UPDATE user_projects SET personal_models=CAST(:s AS jsonb) WHERE id=:p"),
                          dict(s=json.dumps(slots), p=pid))
        except Exception:
            if new_ref:
                os.environ.pop(new_ref, None)
            raise
        if old:
            os.environ.pop(old["ref"], None)
        return public(slots)

    @router.put(base)
    def save(pid: str, data: dict, user=Depends(require_user)):
        return change(user["id"], pid, data.get("role"), data)

    @router.delete(base + "/{role}")
    def remove(pid: str, role: str, user=Depends(require_user)):
        return change(user["id"], pid, role)
