"""会话自动起标题：在后端 run 完成后用模型给会话起一个通俗中文短标题。

设计：
- post_hook 在 run 完成时触发，拿到 run_output / session。
- 仅当会话还没有「人工名字」时生成（首轮或仍为默认空名），避免覆盖用户手动改的名字。
- 用平台已有模型配置（app.settings.default_model）调网关，不需要额外 key。
"""

from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)

# 标题素材与长度限制
MAX_MATERIAL_CHARS = 1000
MAX_TITLE_CHARS = 30

TITLE_SYSTEM_PROMPT = (
    "你是会话标题生成器：根据对话内容起一个中文标题。"
    "要求：1) 30 字以内；2) 让读者一眼获取关键信息：在做什么、具体对象或问题、结果或状态；"
    "3) 用通俗日常的中文，10 岁左右孩子也能懂，避免专业术语、英文和内部编号；"
    "4) 不要引号、不要解释、不要以「标题：」开头。只输出标题本身。"
)


def squash(text: str) -> str:
    """把换行和多余空白压成单个空格。"""
    return " ".join(str(text or "").split())


def extract_title_material(run_input: Any = None, content: Any = None) -> str:
    """把一次 run 的输入和输出合成标题素材，截断到 MAX_MATERIAL_CHARS。"""
    parts: list[str] = []
    inp = squash(run_input) if run_input is not None else ""
    out = squash(content) if content is not None else ""
    if inp:
        parts.append(f"用户输入：{inp}")
    if out:
        parts.append(f"助手回复：{out}")
    return "\n".join(parts)[:MAX_MATERIAL_CHARS].strip()


def clean_generated_title(raw: str) -> str:
    """清洗模型输出：去引号、换行、首尾标点，只取第一句，限长。"""
    text = str(raw or "")
    text = text.replace("\r", " ").replace("\n", " ")
    text = text.strip(" \t\"'“”‘’。、，,.:：;；!！?？")
    text = text.replace("“", "").replace("”", "").replace("‘", "").replace("’", "").replace('"', "").replace("'", "")
    first = text.split("。")[0].split("！")[0].split("？")[0].split("!")[0].split("?")[0].strip()
    return first[:MAX_TITLE_CHARS]


def should_auto_title(session_data: Optional[dict[str, Any]]) -> bool:
    """是否应该自动起标题：会话还没有 session_name（或为空）时。"""
    data = session_data or {}
    name = data.get("session_name")
    return not (isinstance(name, str) and name.strip())


def generate_session_title(model: Any, material: str) -> str:
    """调模型生成标题并清洗；失败返回空字符串（不抛异常）。"""
    if not material:
        return ""
    try:
        from agno.models.message import Message

        response = model.response(
            messages=[
                Message(role="system", content=TITLE_SYSTEM_PROMPT),
                Message(role="user", content=material),
            ]
        )
        raw = getattr(response, "content", None) or ""
        return clean_generated_title(raw)
    except Exception as exc:  # noqa: BLE001 - hook 不应让主流程失败
        logger.warning("session title generation failed: %s", exc)
        return ""


def derive_sub_session_title(
    parent_title: str | None, role_name: str | None, max_len: int = MAX_TITLE_CHARS
) -> str:
    """由父会话标题派生子会话标题：父标题（角色名），总长不超过 max_len。"""
    parent = squash(parent_title or "")
    role = squash(role_name or "")
    if not parent:
        return role[:max_len]
    if not role:
        return parent[:max_len]
    suffix = f"（{role}）"
    budget = max_len - len(suffix)
    if budget <= 0:
        return suffix[-max_len:] if len(suffix) > max_len else suffix
    trimmed = parent[:budget].rstrip()
    return f"{trimmed}{suffix}"


def _get_attr(obj: Any, name: str, default: Any = None) -> Any:
    """兼容 dict 与对象（AgentSession/TeamSession/RunOutput）两种形态取字段。"""
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _session_material_from_runs(session: Any) -> str:
    """从 session 的 runs 取首条 run 的输入/输出作为标题素材。"""
    runs = _get_attr(session, "runs") or []
    if not isinstance(runs, list) or not runs:
        return ""
    first = runs[0]
    run_input = _get_attr(first, "run_input")
    if run_input is None:
        run_input = _get_attr(first, "input")
    content = _get_attr(first, "content")
    return extract_title_material(run_input, content)


def backfill_unnamed_sessions(db: Any, model_factory: Any) -> int:
    """扫描未命名且有内容的会话，生成并写回标题；返回处理条数。

    覆盖不走 post_hooks 的会话（DB 组件 / claude-agent-sdk external agent 等）。
    """
    changed = 0
    try:
        sessions = db.get_sessions(sort_by="updated_at", sort_order="desc")
    except Exception as exc:  # noqa: BLE001 - 后台循环不应打断服务
        logger.warning("list sessions for title backfill failed: %s", exc)
        return 0
    if isinstance(sessions, tuple):
        sessions = sessions[0]
    for session in sessions or []:
        if session is None:
            continue
        session_data = _get_attr(session, "session_data") or {}
        current_name = session_data.get("session_name") if isinstance(session_data, dict) else None
        if not should_auto_title({"session_name": current_name}):
            continue
        material = _session_material_from_runs(session)
        if not material:
            continue
        title = generate_session_title(model_factory(), material)
        if not title:
            continue
        session_id = _get_attr(session, "session_id") or _get_attr(session, "agent_session_id")
        session_type = _get_attr(session, "session_type")
        if not session_type:
            cls_name = type(session).__name__
            session_type = "team" if "Team" in cls_name else "workflow" if "Workflow" in cls_name else "agent"
        if not session_id:
            continue
        try:
            from agno.db.base import SessionType

            stype = SessionType(session_type) if isinstance(session_type, str) else session_type
            db.rename_session(session_id=session_id, session_type=stype, session_name=title)
            changed += 1
            logger.info("session title backfilled: %s -> %s", session_id, title)
        except Exception as exc:  # noqa: BLE001
            logger.warning("rename session %s failed: %s", session_id, exc)
    return changed


def make_title_hook(model_factory, db: Any = None):
    """构造 post_hook：run 结束时会话无名字则生成标题并写入 session_data。

    model_factory() 延迟取模型（复用平台配置）；session_data 会在 run 结束后被
    persist_run_in_session 一并保存，所以这里只改内存对象即可。

    传入 db 时，写名前先回读数据库当前的 session_name：run 进行中用户可能已手动改名，
    此时内存里的 session_data 仍是旧值，直接写自动标题并随会话落库会把用户名字覆盖掉。
    """

    def _read_db_name(session: Any) -> str:
        if db is None:
            return ""
        session_id = _get_attr(session, "session_id") or _get_attr(session, "agent_session_id")
        if not session_id:
            return ""
        try:
            # 只取 1 条 run：只需 session_name，避免长会话每轮结束全量读 runs
            stored = db.get_session(session_id, runs_limit=1)
        except Exception as exc:  # noqa: BLE001 - 读库失败不阻断自动命名
            logger.warning("read session %s for title check failed: %s", session_id, exc)
            return ""
        data = _get_attr(stored, "session_data") if stored is not None else None
        name = data.get("session_name") if isinstance(data, dict) else None
        return name.strip() if isinstance(name, str) else ""

    def session_title_hook(run_output: Any = None, session: Any = None, **_kwargs: Any) -> None:
        if session is None:
            return
        if not should_auto_title(getattr(session, "session_data", None)):
            return
        # 数据库里已有名字（用户手动改名）：同步回内存，避免 run 结束保存时用空名/旧值覆盖
        db_name = _read_db_name(session)
        if db_name:
            if session.session_data is None:
                session.session_data = {}
            session.session_data["session_name"] = db_name
            return
        run_input = ""
        run_obj = getattr(run_output, "input", None)
        if run_obj is not None:
            run_input = getattr(run_obj, "input_content_string", lambda: "")()
        material = extract_title_material(run_input, getattr(run_output, "content", None))
        if not material:
            return
        title = generate_session_title(model_factory(), material)
        if not title:
            return
        if session.session_data is None:
            session.session_data = {}
        session.session_data["session_name"] = title

    return session_title_hook
