"""会话自动起标题的纯函数与 post_hook 测试。"""

import unittest
from types import SimpleNamespace

from app.session_title import (
    clean_generated_title,
    extract_title_material,
    make_title_hook,
    should_auto_title,
)


class ExtractTitleMaterialTest(unittest.TestCase):
    def test_combines_input_and_reply(self) -> None:
        material = extract_title_material("Operate only on Goal 4c22", "例行巡检：共 7 个任务")
        self.assertIn("Operate only on Goal", material)
        self.assertIn("例行巡检", material)

    def test_truncates_long_material(self) -> None:
        material = extract_title_material("x" * 5000, "y" * 5000)
        self.assertLessEqual(len(material), 1000)

    def test_empty_inputs_return_empty(self) -> None:
        self.assertEqual(extract_title_material(None, None), "")
        self.assertEqual(extract_title_material("", ""), "")


class CleanGeneratedTitleTest(unittest.TestCase):
    def test_strips_quotes_newlines_and_punctuation(self) -> None:
        self.assertEqual(clean_generated_title("  “检查任务并签收”。\n "), "检查任务并签收")
        self.assertEqual(clean_generated_title('"修复页面宽度问题"'), "修复页面宽度问题")

    def test_limits_length(self) -> None:
        self.assertLessEqual(len(clean_generated_title("一" * 60)), 30)

    def test_keeps_meaningful_longer_title(self) -> None:
        title = "修好电视遥控器返回键失灵和页面右边被面板挡住的问题"
        self.assertEqual(clean_generated_title(title), title)

    def test_empty_returns_empty(self) -> None:
        self.assertEqual(clean_generated_title("  \n "), "")


class ShouldAutoTitleTest(unittest.TestCase):
    def test_empty_or_missing_name_allows(self) -> None:
        self.assertTrue(should_auto_title(None))
        self.assertTrue(should_auto_title({}))
        self.assertTrue(should_auto_title({"session_name": "   "}))

    def test_existing_name_blocks(self) -> None:
        self.assertFalse(should_auto_title({"session_name": "我起的标题"}))


class TitleHookTest(unittest.TestCase):
    def test_hook_sets_session_name_when_empty(self) -> None:
        fake_model = SimpleNamespace(
            response=lambda messages: SimpleNamespace(content="“检查任务并签收”。")
        )
        hook = make_title_hook(lambda: fake_model)
        session = SimpleNamespace(session_data=None)
        run_output = SimpleNamespace(
            input=SimpleNamespace(input_content_string=lambda: "Operate only on Goal 4c22"),
            content="例行巡检：共 7 个任务",
        )
        hook(run_output=run_output, session=session)
        self.assertEqual(session.session_data["session_name"], "检查任务并签收")

    def test_hook_keeps_existing_name(self) -> None:
        called = []

        def response(messages):  # pragma: no cover - 不应被调用
            called.append(1)
            return SimpleNamespace(content="新标题")

        hook = make_title_hook(lambda: SimpleNamespace(response=response))
        session = SimpleNamespace(session_data={"session_name": "用户自己起的"})
        run_output = SimpleNamespace(input=None, content="回复")
        hook(run_output=run_output, session=session)
        self.assertEqual(session.session_data["session_name"], "用户自己起的")
        self.assertEqual(called, [])

    def test_hook_survives_model_failure(self) -> None:
        def boom(messages):
            raise RuntimeError("gateway down")

        hook = make_title_hook(lambda: SimpleNamespace(response=boom))
        session = SimpleNamespace(session_data=None)
        run_output = SimpleNamespace(input=None, content="回复")
        hook(run_output=run_output, session=session)
        self.assertIsNone(session.session_data)


if __name__ == "__main__":
    unittest.main()
