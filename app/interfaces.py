"""Reach Super Agent through MCP and, when configured, Slack."""

from collections.abc import Callable
from os import getenv
from typing import Any

from agno.os import AgentOS, MCPConfig
from agno.tools import Toolkit
from agno.tools.company import CompanyTools
from agno.tools.slack import SlackTools

from db import get_postgres_db


def _slack_bot_token() -> str | None:
    # Both the interface and the tools turn on together.
    return getenv("SLACK_BOT_TOKEN") if getenv("SLACK_SIGNING_SECRET") else None


def get_slack_tools() -> list[Callable[..., str]]:
    token = _slack_bot_token()
    if not token:
        return []
    slack = SlackTools(token=token)
    return [slack.get_channel_history, slack.get_thread, slack.send_message, slack.send_message_thread]


def _env_list(name: str, default: str = "") -> list[str]:
    # 逗号分隔的环境变量转为去空白后的非空列表（例如 MCP_ALLOWED_HOSTS=100.64.0.4,192.168.0.116）
    return [item.strip() for item in getenv(name, default).split(",") if item.strip()]


def company_mcp_tools() -> list:
    """把 CompanyTools 的各方法摊平成 MCP 工具，供外部 agent（如 director）直接调用。

    MCP 调用会绕过需要人工确认（requires_confirmation）的审批步骤，所以这类工具不发布；
    其余公司查询/提案/知识库/决策日志方法原样发布。
    """
    toolkit = CompanyTools(
        get_postgres_db(),
        exclude_tools=["confirm_company_details", "update_goal_objective"],
    )
    return list(toolkit.get_functions().values())


def company_task_mcp_tools(agent_os: AgentOS) -> list:
    """把 CompanyTaskTools 的非确认类方法摊平成 MCP 工具（启动任务、发消息、查状态等）。

    CompanyTaskTools 绑定 AgentOS 的 Company 执行器，需要运行时对象；
    需要人工确认（requires_confirmation）的方法在 MCP 面上会被跳过审批步骤，必须排除。
    """
    from agno.os.manager.company_tasks import CompanyTaskTools

    toolkit = CompanyTaskTools(agent_os)
    return [
        function
        for function in toolkit.get_async_functions().values()
        if not getattr(function, "requires_confirmation", False)
    ]


class CompanyTransitionTools(Toolkit):
    """任务生命周期流转工具：把任务在 backlog/ready/in_review/done/cancelled 之间推进。

    与 HTTP 路由 `POST /company/tasks/{id}/transitions` 走同一套经理层校验（状态机、执行器、
    attempt、进行中的 run 阻断），但以 MCP 工具形式提供给 director 等外部 agent。
    """

    def __init__(self, agent_os: AgentOS):
        from weakref import ref

        self._agent_os_ref = ref(agent_os)
        super().__init__(
            name="company_transition",
            tools=[self.transition_company_task],
            async_tools=[(self.atransition_company_task, "transition_company_task")],
        )

    def transition_company_task(
        self,
        task_id: str,
        target: str,
        reason: str,
        executor_type: str | None = None,
        executor_id: str | None = None,
        attempt: int | None = None,
        _agno_run_context: Any = None,
    ) -> str:
        """A Company Task 的状态流转（同步入口占位，异步运行请用 atransition_company_task）。

        Args:
            task_id: 要流转的任务 ID。
            target: 目标状态，只能是 ready / in_review / done / cancelled / backlog 之一（in_progress 需用 start_company_task 启动）。
            reason: 流转原因，必填非空。
            executor_type: 仅在 target=ready 时可选，agent / team / workflow；不填则沿用任务当前执行器，或默认 Mini Agent。
            executor_id: 与 executor_type 成对出现。
            attempt: 回答某个需要输入的 attempt 时传入对应 attempt 号。
        """
        return "任务流转需要异步运行；请通过 MCP 调用异步入口。"

    async def atransition_company_task(
        self,
        task_id: str,
        target: str,
        reason: str,
        executor_type: str | None = None,
        executor_id: str | None = None,
        attempt: int | None = None,
        _agno_run_context: Any = None,
    ) -> str:
        """A Company Task 的状态流转（in_review → done 签收、in_review → ready 返工、取消等）。

        与 HTTP 路由 `POST /company/tasks/{id}/transitions` 同语义：
        - target=in_progress 不允许：用 start_company_task 启动 run；
        - target=ready 时可选指定执行器，不填则沿用任务当前执行器，都没有时默认 agent miniagent；
        - 任务正在运行（queued/running/paused）或状态机不允许时拒绝并说明原因。

        Args:
            task_id: 要流转的任务 ID。
            target: 目标状态，ready / in_review / done / cancelled / backlog 之一。
            reason: 流转原因，必填非空。
            executor_type: 仅 target=ready 时可选，agent / team / workflow。
            executor_id: 与 executor_type 成对出现。
            attempt: 回答需要输入的 attempt 时传入对应 attempt 号。
        """
        from agno.company.execution import _pending_task_attempt
        from agno.db.schemas.tasks import task_attempt, task_needs_input, task_transition_blocker, task_worker
        from agno.job_queue.session import HOLDING_STATUSES
        from agno.os.manager.company_tasks import CompanyTaskTools
        from agno.os.routers.company.runs import _StartCaller, _TaskStarter
        from agno.os.routers.company.schema import _ready_executor

        agent_os = self._agent_os_ref()
        if agent_os is None or getattr(agent_os, "_company_db", None) is None:
            return "Company is not running here."
        task_tools = CompanyTaskTools(agent_os)
        try:
            authority, user_id = task_tools._person(agent_os, _agno_run_context, "transition Company work")
            starter = _TaskStarter(agent_os)
            value = await starter.task(task_id)
            if target == "in_progress":
                return (
                    "Not done: 启动任务请用 start_company_task；流转接口不能直接进入 in_progress。"
                )
            if target == "ready":
                try:
                    executor_type, executor_id = _ready_executor(executor_type, executor_id)
                except ValueError as exc:
                    return f"Not done: {exc}"
                asked = task_needs_input(value)
                answers = task_worker(value) in (None, (executor_type, executor_id))
                if asked is not None and answers and attempt is None:
                    return (
                        f"Not done: 该任务在等输入（attempt {asked['attempt']}），"
                        f"这个 reason 会作为回答记录，请带上 attempt={asked['attempt']} 重新调用。"
                    )
                caller = _StartCaller.for_authority(getattr(agent_os, "_company_app", None), authority, user_id)
                await caller.require_accept(starter.endpoint({"executor_type": executor_type, "executor_id": executor_id}))
            # 与 HTTP 路由一致：检查任务是否被进行中的 run 持有，防止流转与执行冲突
            existing = value
            pending = _pending_task_attempt(existing) is not None
            closing = target in {"in_review", "done"} and bool(existing.get("job_id")) and not existing.get("result")
            if (pending or closing) and getattr(agent_os, "_company_app", None) is not None:
                queue = getattr(agent_os._company_app.state, "queue_worker", None)
                if queue is not None and existing.get("job_id"):
                    try:
                        job = await queue.store.get_job(existing["job_id"], strict=True)
                    except TypeError:
                        job = await queue.store.get_job(existing["job_id"])
                    except Exception:
                        return "Not done: 无法确认任务 run 状态，请稍后重试。"
                    if job is not None and job["status"] in HOLDING_STATUSES:
                        return f"Not done: 任务 run 正在执行中（{job['status']}），请先 start/cancel 或等它结束。"
            if attempt is not None and task_attempt(existing) != attempt:
                return f"Not done: 该任务的 attempt 是 {task_attempt(existing)}，不是 {attempt}，请重新读取任务。"
            blocked = task_transition_blocker(existing, target, run_holding=False)
            if blocked is not None and target != "ready":
                # ready→ready 允许换执行器（经理层另有校验），其余先明确拒绝
                return f"Not done: {blocked}"
            from agno.company.routines import _manager_call

            # 与 HTTP 路由一致：回答「需要输入」时绑定读取到的 transitions，防止并发的回答错位
            bound_extra: dict[str, Any] = {}
            if target == "ready" and (existing.get("result") or {}).get("needs_input"):
                bound_extra["expected_transitions"] = existing["transitions"]
            record = await _manager_call(
                starter.manager,
                "transition_task",
                task_id=task_id,
                target=target,
                reason=reason,
                accepted_by=user_id,
                executor_type=executor_type,
                executor_id=executor_id,
                expected_updated_at=existing["updated_at"],
                expected_status=existing["status"],
                expected_job_id=existing.get("job_id"),
                **bound_extra,
            )
            if record is None:
                return "Not done: 任务在流转期间被其他操作修改，请重新读取后重试。"
            return f"已流转任务 {task_id}：{existing['status']} -> {target}（原因：{reason}）。"
        except PermissionError as exc:
            return f"Not done: {exc}"
        except LookupError as exc:
            return f"Not done: {exc}"
        except ValueError as exc:
            return f"Not done: {exc}"
        except Exception as exc:  # noqa: BLE001 - 工具边界统一转为文本拒绝
            return f"Not done: {exc}"


def company_transition_mcp_tools(agent_os: AgentOS) -> list:
    """把任务流转工具发布为 MCP 函数（不含人工确认门禁）。"""
    toolkit = CompanyTransitionTools(agent_os)
    return [toolkit.async_functions["transition_company_task"]]


def attach_interfaces(agent_os: AgentOS) -> None:
    """Add Super Agent to the built-in MCP tools; optionally attach Slack."""
    manager = agent_os.manager
    if manager is None:
        raise RuntimeError("Super Agent must be configured before attaching interfaces.")
    agent_os.mcp = MCPConfig(
        tools=[
            manager.as_tool(
                name="super_agent",
                title="Super Agent",
                description="Talk to Super Agent on this AgentOS.",
            ),
            *company_mcp_tools(),
            *company_task_mcp_tools(agent_os),
            *company_transition_mcp_tools(agent_os),
        ],
        default_tools=True,
        # 允许局域网 IP 访问 MCP：Host 校验放行指定主机名，Origin 校验放行指定来源。
        allowed_hosts=_env_list("MCP_ALLOWED_HOSTS") or None,
        allowed_origins=_env_list("MCP_ALLOWED_ORIGINS") or None,
    )
    token = _slack_bot_token()
    if token:
        from agno.os.interfaces.slack import Slack

        agent_os.interfaces.append(
            Slack(
                team=manager,
                token=token,
                streaming=True,
                authorize_senders=True,
                resolve_user_identity=True,
                reply_to_thread_after_mention=True,
                loading_text="Pulling the thread...",
            )
        )
