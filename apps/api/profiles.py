"""User-selected provider slots. URLs and credentials remain operator controlled."""
import os
from fastapi import Depends, HTTPException
import sqlalchemy as sa

from . import llm


def profiles():
    slots = {"generate": llm.settings(), "review": llm.settings("ZHIJING_REVIEW_")}
    for i in range(1, 9):
        prefix = f"ZHIJING_PROVIDER_{i}_"
        if os.getenv(prefix + "BASE_URL") and os.getenv(prefix + "MODEL"):
            slots[str(i)] = llm.settings(prefix)
    return slots


def choices(c, uid):
    row = c.execute(sa.text("SELECT generate,review FROM model_choices WHERE uid=:u"), {"u": uid}).first()
    return dict(row._mapping) if row else {"generate": "generate", "review": "review"}


def selected(c, uid, kind, pid=None):
    from .personal import resolve
    for scope in ([pid, None] if pid else [None]):
        override = resolve(c, uid, scope, kind)
        if override:
            return override
    cfg = profiles().get(choices(c, uid)[kind])
    if not cfg:
        raise HTTPException(409, "已选择的模型已下线，请重新配置")
    return cfg


def install(router, engine, require_user):
    @router.get("/models")
    def get_models(user=Depends(require_user)):
        with engine.connect() as c:
            names = {"generate": "默认生成", "review": "默认审核"}
            return dict(**choices(c, user["id"]), profiles=[
                dict(id=k, title=names.get(k, "服务 " + k), model=v.model,
                     host=v.host, configured=not v.reason) for k, v in profiles().items()])

    @router.put("/models")
    def configure(data: dict, user=Depends(require_user)):
        slots = profiles()
        g, r = data.get("generate"), data.get("review")
        if (set(data) != {"generate", "review"} or not isinstance(g, str) or not isinstance(r, str)
                or g not in slots or r not in slots or slots[g].reason or slots[r].reason
                or slots[g].model.casefold() == slots[r].model.casefold()):
            raise HTTPException(400, "请选择两个已配置且名称不同的模型")
        with engine.begin() as c:
            c.execute(sa.text("""INSERT INTO model_choices VALUES (:u,:g,:r)
                ON CONFLICT(uid) DO UPDATE SET generate=:g, review=:r"""),
                dict(u=user["id"], g=g, r=r))
        return get_models(user)

    @router.post("/models/probe")
    def probe(data: dict, user=Depends(require_user)):
        key = data.get("id")
        cfg = profiles().get(key) if isinstance(key, str) else None
        if (not cfg or cfg.reason or set(data) != {"id", "confirmedHost"}
                or data.get("confirmedHost") != cfg.host):
            raise HTTPException(400, "服务未配置")
        with llm.generation_slot(user["id"]):
            llm.suggest(cfg, "合成连通性测试。请返回空的 candidates 数组。")
        return {"ok": True}
