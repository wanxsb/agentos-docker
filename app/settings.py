"""
App Settings
============

Shared runtime objects for the platform.
"""

from os import getenv

from agno.models.openai import OpenAIChat

# 本地体验：模型走 llm.diandanbao.com 网关（OpenAI 兼容接口）。
# 网关地址与密钥从环境变量读取，未设置时回退到默认值。
GATEWAY_BASE_URL = getenv("MODEL_GATEWAY_BASE_URL", "https://llm.diandanbao.com/v1")
GATEWAY_API_KEY = getenv("MODEL_GATEWAY_API_KEY", "")
DEFAULT_MODEL_ID = getenv("MODEL_GATEWAY_MODEL", "deepseek-v4.1-flash")


def _gateway_model(model_id: str) -> OpenAIChat:
    # 网关（llm.diandanbao.com 的 deepseek）不支持 OpenAI 的 developer 角色，把 system 映射回 system。
    role_map = {
        "system": "system",
        "user": "user",
        "assistant": "assistant",
        "tool": "tool",
        "model": "assistant",
    }
    return OpenAIChat(
        id=model_id,
        base_url=GATEWAY_BASE_URL,
        api_key=GATEWAY_API_KEY or "placeholder",
        role_map=role_map,
    )


def default_model() -> OpenAIChat:
    """Fresh model instance per agent — avoids shared-state footguns."""
    return _gateway_model(DEFAULT_MODEL_ID)


def super_agent_model() -> OpenAIChat:
    """Model for Super Agent and CompanyOS."""
    return _gateway_model(DEFAULT_MODEL_ID)
