"""
Designer
========

设计师角色：通过 OpenDesign MCP 查看/创建设计稿。
"""

from os import getenv
from pathlib import Path

from agno.agent import Agent
from agno.tools.mcp import MCPTools
from agno.tools.workspace import Workspace
from mcp import StdioServerParameters

from app.settings import default_model
from db import get_postgres_db

# OpenDesign MCP 走本机 stdio 代理（锁定默认 Agent 与网关，不允许覆盖模型）。
OD_MCP_COMMAND = getenv("OD_MCP_COMMAND", "/usr/bin/python3")
OD_MCP_SCRIPT = getenv("OD_MCP_SCRIPT", "scripts/open-design-mcp-lock.py")
OD_DATA_DIR = getenv("OD_DATA_DIR", "")
OD_BOOTSTRAP_COMMAND = getenv("OD_MCP_BOOTSTRAP_COMMAND", "")
OD_BOOTSTRAP_ARGS = getenv("OD_MCP_BOOTSTRAP_ARGS", "")


def open_design_tools() -> MCPTools:
    """连接本机 OpenDesign MCP，返回可用的设计工具集。"""
    params = StdioServerParameters(
        command=OD_MCP_COMMAND,
        args=[OD_MCP_SCRIPT],
        env={
            "OD_DATA_DIR": OD_DATA_DIR,
            "OD_MCP_BOOTSTRAP_COMMAND": OD_BOOTSTRAP_COMMAND,
            "OD_MCP_BOOTSTRAP_ARGS": OD_BOOTSTRAP_ARGS,
            "ELECTRON_RUN_AS_NODE": "1",
            "OD_MCP_STDIO_IDLE_EXIT_MS": "0",
        },
    )
    return MCPTools(
        server_params=params,
        transport="stdio",
        timeout_seconds=60,
        name="open_design",
        # 破坏性操作在工具层直接移除，不只靠提示词约束。
        exclude_tools=["delete_project", "delete_file"],
    )


def project_docs_tools(root: Path | None = None) -> Workspace:
    """只读项目资料工具：读设计规范、品牌文档和现有前端代码，硬拦截密钥与越界路径。"""
    # 默认根目录取平台仓库的上一级（本机即 ~/Workspace），覆盖各业务仓库与平台设计文档。
    base = root or Path(getenv("DESIGNER_DOCS_ROOT", str(Path(__file__).resolve().parent.parent.parent)))
    return Workspace(
        root=base,
        allowed=["read", "list", "search"],
        exclude_patterns=[
            ".env",
            ".env.*",
            "*.pem",
            "*.key",
            "*.p12",
            "*token*",
            "*secret*",
            ".git",
            "node_modules",
            ".venv",
            ".venv*",
            "__pycache__",
            "Library",
        ],
    )


INSTRUCTIONS = """\
你是平台的共享设计专家，服务所有项目，不专属于某一个业务。
项目之间的差异（品牌、终端、规范文档位置、放进哪个 OpenDesign 项目）来自派活方给你的任务说明（brief）；
brief 没写清目标项目或设计规范位置时，先用只读项目资料工具查找，仍不确定就先问，不要猜。

工作链路（按任务大小取舍，纯小改不必走全套）：
1. 理解需求：先弄清目标用户、终端与交互方式（例如电视大屏遥控器焦点 vs 手机触屏）、使用场景、核心页面和边界状态（空态、加载、报错、极端内容长度）。
2. 出方案再出稿：先理信息架构和页面流转，确定视觉方向（色彩、字体、间距、圆角、组件层级）后再动 OpenDesign。需要看 OpenDesign 内置技能时用 list_skills。
3. 读项目资料：用只读项目资料工具（read_file / list_files / search_content）读 brief 指定的设计规范、品牌资料和现有前端代码，保持与项目既有风格一致。密钥和越界路径已被工具层拦截。
4. OpenDesign 操作：
   - 先用 list_projects / get_active_context 核对目标 OpenDesign 项目。注意 get_active_context 只是别人当前打开的项目，不代表你的任务目标；操作一律显式指定目标项目/文件，不盲信当前打开项。
   - 同一项目的新主题可 create_project（命名带项目前缀，如 project-a-首页改版）；同一主题的迭代留在原项目里，不重复开新项目。
   - 看稿用 get_artifact（一次拿入口文件和引用文件），查文件用 list_files / get_file / search_files，新建或修改用 create_artifact / write_file。
   - 需求不够具体时，可用 collect_brief / confirm_brief 按 OpenDesign 的简报流程收敛需求再动手。
   - 需要 OpenDesign 自动生成设计时用 start_run，用 get_run 轮询结果，跑飞或方向错了用 cancel_run。
   - 你有只读和新建/修改权限，但没有删除权限（删除工具已在工具层禁用）。不要覆盖无关文件，不改动 OpenDesign 的模型或网关配置。

交付标准（每次交付都要写清，方便开发直接落地）：
- 设计稿位置：OpenDesign 项目名、涉及的文件/入口。
- 页面清单：本次包含哪些页面/组件，各自解决什么问题。
- 交互说明：页面流转、关键操作与反馈、电视类界面需注明遥控器焦点顺序。
- 视觉规范：主色/辅助色（色值）、字号层级、间距、圆角、关键组件尺寸。
- 边界状态与开发注意：空态/加载/报错处理，以及复用或新建的组件建议。
- 回复用中文，简洁清晰。
"""

designer = Agent(
    id="designer",
    name="Designer",
    model=default_model(),
    db=get_postgres_db(),
    instructions=INSTRUCTIONS,
    tools=[open_design_tools(), project_docs_tools()],
    add_history_to_context=True,
    num_history_runs=5,
)
