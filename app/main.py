"""
AgentOS Entrypoint
==================
"""

from os import getenv
from pathlib import Path
from typing import Any

from agno.compaction import Compaction
from agno.job_queue import QueueConfig
from agno.os import AgentOS, AgentOSAuth, CompanyConfig, OSManager

# from agents.coding_agents import create_claude_agent
# from agents.coding_agents import create_codex_agent
from app.auth import authorization, user_directory
from app.company import goals
from app.interfaces import attach_interfaces, get_slack_tools
from app.registry import get_github_tools, get_web_tools, registry, shared_knowledge, shared_learning, shared_notes
import asyncio
from contextlib import asynccontextmanager

from app.session_title import backfill_unnamed_sessions, make_title_hook
from app.settings import super_agent_model
from agents.designer import designer
from db import get_postgres_db

runtime_env = getenv("RUNTIME_ENV", "prd")
agentos_url = getenv("AGENTOS_URL", "http://127.0.0.1:8000")
agentos_root = Path(__file__).resolve().parent.parent
db = get_postgres_db()

agents: list[Any] = [
    # create_claude_agent(),
    # create_codex_agent(),
    designer,
]

agent_os = AgentOS(
    # Platform components
    agents=agents,
    registry=registry,
    filesystem=[shared_notes],
    knowledge=[shared_knowledge],
    # Platform configuration
    db=db,
    mcp=True,
    tracing=True,
    scheduler=True,
    # 队列单次运行的超时时间：默认 3600 秒对长任务偏短，放宽到 7200 秒。
    queue=QueueConfig(durable=True, db=db, timeout_seconds=7200),
    scheduler_base_url=agentos_url,
    config=str(agentos_root / "app" / "config.yaml"),
    # Platform access
    user_isolation=True,
    mcp_auth=AgentOSAuth.from_env() if runtime_env != "dev" else None,
    user_directory=user_directory,
    authorization=authorization if runtime_env != "dev" else False,
    # Super Agent
    manager=OSManager(
        # Super Agent sends proactive updates to the Slack channel set in AGENTOS_PROACTIVE_CHANNEL.
        proactive=True,
        model=super_agent_model(),
        tools=[*get_web_tools(), *get_github_tools(), *get_slack_tools()],
        root=agentos_root,
        notes=shared_notes,
        learning=shared_learning,
        # A long conversation is summarized if it's over 512,000 tokens at the start of the run.
        # A request that the model refuses as too long is summarized and sent again.
        compaction=Compaction(compact_at_tokens=512_000, on_context_overflow=True),
    ),
    # CompanyOS
    company=CompanyConfig(
        goals=goals,
        model=super_agent_model(),
    ),
)
attach_interfaces(agent_os)

# 会话自动起标题：给所有可承载 hook 的组件（agent / team / workflow 内嵌 agent）挂 run 后回调。
# hook 在 run 完成、session 持久化之前执行，只改内存里的 session_data，由 agno 随会话一起落库。
# 复用平台已配置的模型（default_model），不需要额外 key；官方 os.agno.com 与 Control Plane 都生效。
_title_hook = make_title_hook(super_agent_model, db=db)
for _component in agent_os._iter_component_carriers():
    if hasattr(_component, "post_hooks"):
        _hooks = list(getattr(_component, "post_hooks", None) or [])
        if not any(getattr(h, "__name__", "") == "session_title_hook" for h in _hooks):
            _hooks.append(_title_hook)
            _component.post_hooks = _hooks

app = agent_os.get_app()


# 周期扫描未命名会话并补标题（覆盖不走 post_hooks 的 DB 组件 / external agent）。
# AgentOS 已设置 lifespan，on_event("startup") 不会触发，所以包装 router.lifespan_context 在启动时起后台任务。
_orig_lifespan = app.router.lifespan_context


@asynccontextmanager
async def _session_title_lifespan(app_instance):
    async def _loop() -> None:
        while True:
            try:
                await asyncio.to_thread(backfill_unnamed_sessions, db, super_agent_model)
            except Exception as exc:  # noqa: BLE001 - 后台循环不应打断服务
                print(f"session title backfill loop error: {exc}")
            await asyncio.sleep(60)

    task = asyncio.create_task(_loop())
    try:
        async with _orig_lifespan(app_instance) as state:
            yield state
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


app.router.lifespan_context = _session_title_lifespan


if __name__ == "__main__":
    agent_os.serve(app="app.main:app", host="0.0.0.0", port=8000, reload=False)
