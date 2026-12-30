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


def make_title_hook(model_factory):
    """构造 post_hook：run 结束时会话无名字则生成标题并写入 session_data。

    model_factory() 延迟取模型（复用平台配置）；session_data 会在 run 结束后被
    persist_run_in_session 一并保存，所以这里只改内存对象即可。
    """

    def session_title_hook(run_output: Any = None, session: Any = None, **_kwargs: Any) -> None:
        if session is None:
            return
        if not should_auto_title(getattr(session, "session_data", None)):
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
