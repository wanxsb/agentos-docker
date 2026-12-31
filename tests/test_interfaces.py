"""AgentOS MCP 接口测试：CompanyTools 作为 MCP 工具发布。"""

import unittest
from unittest.mock import MagicMock, patch

from agno.db.sqlite import SqliteDb


class CompanyMcpToolsTest(unittest.TestCase):
    def test_company_tools_expose_company_methods_and_skip_confirmation_gated(self) -> None:
        """CompanyTools 以 MCP 工具发布时包含公司查询/派发方法，并排除需要人工确认的工具。"""
        from app.interfaces import company_mcp_tools

        # SqliteDb 内存在测试中即用，不触碰真实数据库表；这里只验证工具面。
        db = SqliteDb(db_file=":memory:")
        with patch("app.interfaces.get_postgres_db", return_value=db):
            tools = company_mcp_tools()

        names = {tool.name for tool in tools}
        self.assertIn("list_company_tasks", names)
        self.assertIn("propose_company_task", names)
        self.assertIn("list_company_goals", names)
        self.assertIn("list_company_projects", names)
        self.assertIn("create_company_goal", names)
        self.assertIn("create_goal_routine", names)
        self.assertIn("read_company_wiki", names)
        self.assertIn("list_company_wiki", names)
        # 需要人工确认的工具在 MCP 面上会跳过审批步骤，必须排除
        self.assertNotIn("confirm_company_details", names)
        self.assertNotIn("update_goal_objective", names)

    def test_mcp_config_keeps_default_tools_and_super_agent(self) -> None:
        """attach_interfaces 发布的 MCP 工具面同时保留默认工具与 super_agent。"""
        from app.interfaces import attach_interfaces

        os_ = MagicMock()
        os_.manager.as_tool.return_value = MagicMock()
        with patch("app.interfaces.company_mcp_tools", return_value=[]):
            attach_interfaces(os_)

        config = os_.mcp
        self.assertTrue(config.default_tools)
        tool_names = [getattr(t, "name", None) for t in config.tools or []]
        # super_agent 的 as_tool mock 没有 name，这里只验证调用参数被传入
        os_.manager.as_tool.assert_called_once()
        self.assertEqual(os_.manager.as_tool.call_args.kwargs.get("name"), "super_agent")


class CompanyTaskMcpToolsTest(unittest.TestCase):
    def test_task_tools_expose_start_and_message_and_skip_confirmation_gated(self) -> None:
        """CompanyTaskTools 以 MCP 工具发布时包含启动/消息/状态方法，并排除需要人工确认的工具。"""
        from app.interfaces import company_task_mcp_tools

        os_ = MagicMock()
        os_._company_app = MagicMock()
        tools = company_task_mcp_tools(os_)

        names = {tool.name for tool in tools}
        self.assertIn("start_company_task", names)
        self.assertIn("message_company_task", names)
        self.assertIn("get_company_task_status", names)
        self.assertIn("add_company_task", names)
        # 需要人工确认的工具在 MCP 面上会跳过审批步骤，必须排除
        self.assertNotIn("accept_company_task", names)
        self.assertNotIn("review_company_task", names)
        self.assertNotIn("approve_company_project", names)
        self.assertNotIn("confirm_reassign_company_task", names)
        self.assertNotIn("turn_on_routine_auto_accept", names)

    def test_transition_tool_exposed_without_confirmation_gate(self) -> None:
        """任务流转工具暴露为 MCP 工具，且不带人工确认门禁。"""
        from app.interfaces import company_transition_mcp_tools

        os_ = MagicMock()
        tools = company_transition_mcp_tools(os_)

        names = {tool.name for tool in tools}
        self.assertIn("transition_company_task", names)
        for tool in tools:
            self.assertFalse(getattr(tool, "requires_confirmation", False))

    def test_transition_backlog_to_ready_then_cancelled(self) -> None:
        """transition_company_task 能把任务从 backlog 转为 ready，再取消。"""
        from agno.agent import Agent
        from agno.company import CompanyManager
        from agno.db.sqlite import SqliteDb
        from agno.os import AgentOS, CompanyConfig
        from agno.registry import Registry
        from agno.run import RunContext

        from app.interfaces import CompanyTransitionTools

        db = SqliteDb(db_file=":memory:")
        writer = Agent(id="writer", db=db)
        os_ = AgentOS(
            id="transition-test",
            db=db,
            registry=Registry(agents=[writer]),
            company=CompanyConfig(),
            telemetry=False,
        )
        os_.get_app()
        # 真实 app：无 authorization 中间件，_unsigned 不会误判为“需要登录”
        os_._company_app = os_.get_app()
        manager = CompanyManager(db)
        task = manager.create_task(title="测试任务", brief="验证流转")

        import asyncio

        tools = CompanyTransitionTools(os_)
        ctx = RunContext(run_id="r1", session_id="s1", user_id="director")
        accepted = asyncio.run(
            tools.atransition_company_task(
                task["id"], "ready", "验收通过", executor_type="agent", executor_id="writer",
                _agno_run_context=ctx,
            )
        )
        self.assertIn("ready", accepted.lower())
        stored = manager.get_task(task["id"])
        self.assertEqual(stored["status"], "ready")

        cancelled = asyncio.run(
            tools.atransition_company_task(
                task["id"], "cancelled", "不需要了", _agno_run_context=ctx,
            )
        )
        self.assertIn("cancelled", cancelled.lower())
        self.assertEqual(manager.get_task(task["id"])["status"], "cancelled")


if __name__ == "__main__":
    unittest.main()
