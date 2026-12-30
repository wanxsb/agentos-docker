"""Designer 共享设计专家的外部契约测试。"""

import tempfile
import unittest
from pathlib import Path

from agents.designer import INSTRUCTIONS, open_design_tools, project_docs_tools


class OpenDesignToolsTest(unittest.TestCase):
    def test_destructive_open_design_tools_are_excluded(self) -> None:
        """工具层直接禁用删除项目和删除文件，而不只靠提示词约束。"""
        tools = open_design_tools()
        self.assertIn("delete_project", tools.exclude_tools or [])
        self.assertIn("delete_file", tools.exclude_tools or [])


class ProjectDocsToolsTest(unittest.TestCase):
    def test_read_only_and_blocks_secrets_and_escape(self) -> None:
        """项目资料工具只能读/列/搜；密钥文件和越界路径在工具层被拒。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "workspace"
            (root / "proj" / "docs").mkdir(parents=True)
            (root / "proj" / "docs" / "brand.md").write_text("品牌主色 #112233", encoding="utf-8")
            (root / "proj" / ".env").write_text("SECRET=should-not-leak", encoding="utf-8")
            outside = Path(tmp) / "outside.txt"
            outside.write_text("outside-secret", encoding="utf-8")

            ws = project_docs_tools(root)
            names = set(ws.functions.keys())
            self.assertEqual(names, {"read_file", "list_files", "search_content"})
            self.assertTrue({"write_file", "edit_file", "delete_file", "run_command"}.isdisjoint(names))

            read_file = ws.functions["read_file"].entrypoint
            self.assertIn("品牌主色", read_file("proj/docs/brand.md"))
            self.assertNotIn("should-not-leak", read_file("proj/.env"))
            self.assertIn("Error", read_file("proj/.env"))
            self.assertNotIn("outside-secret", read_file("../outside.txt"))


class InstructionsTest(unittest.TestCase):
    def test_instructions_cover_shared_designer_duties(self) -> None:
        """指令体现跨项目共享定位、完整设计交付链路和上下文隔离。"""
        self.assertIn("共享", INSTRUCTIONS)
        self.assertIn("get_active_context", INSTRUCTIONS)
        self.assertIn("create_project", INSTRUCTIONS)
        self.assertIn("list_skills", INSTRUCTIONS)
        self.assertIn("页面清单", INSTRUCTIONS)
        self.assertIn("交互", INSTRUCTIONS)
        self.assertIn("read_file", INSTRUCTIONS)


if __name__ == "__main__":
    unittest.main()
