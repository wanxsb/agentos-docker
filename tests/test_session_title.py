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
        material = extract_title_material("请帮我整理一下项目计划", "好的：共 7 个任务")
        self.assertIn("请帮我整理一下项目计划", material)
        self.assertIn("共 7 个任务", material)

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
        title = "修复页面右侧被面板挡住和按钮返回不灵的问题"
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
            input=SimpleNamespace(input_content_string=lambda: "请帮我整理一下项目计划"),
            content="好的：共 7 个任务",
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

    def test_hook_skips_when_db_has_user_name(self) -> None:
        """流式期间用户已改名：DB 里已有 session_name，不再自动生成，并把名字同步回内存避免被保存覆盖。"""
        called = []

        def response(messages):  # pragma: no cover - 不应被调用
            called.append(1)
            return SimpleNamespace(content="自动标题")

        class FakeDb:
            def get_session(self, session_id, **kwargs):
                return {
                    "session_id": session_id,
                    "session_data": {"session_name": "用户流式期间改的名字"},
                }

        hook = make_title_hook(lambda: SimpleNamespace(response=response), db=FakeDb())
        session = SimpleNamespace(session_id="s1", session_data=None)
        run_output = SimpleNamespace(input=None, content="回复")
        hook(run_output=run_output, session=session)
        self.assertEqual(called, [])
        self.assertEqual(session.session_data["session_name"], "用户流式期间改的名字")

    def test_hook_generates_when_db_name_empty(self) -> None:
        fake_model = SimpleNamespace(
            response=lambda messages: SimpleNamespace(content="自动标题")
        )

        class FakeDb:
            def get_session(self, session_id, **kwargs):
                return {"session_id": session_id, "session_data": {}}

        hook = make_title_hook(lambda: fake_model, db=FakeDb())
        session = SimpleNamespace(session_id="s1", session_data=None)
        run_output = SimpleNamespace(input=None, content="回复")
        hook(run_output=run_output, session=session)
        self.assertEqual(session.session_data["session_name"], "自动标题")

    def test_hook_ignores_db_read_failure(self) -> None:
        fake_model = SimpleNamespace(
            response=lambda messages: SimpleNamespace(content="自动标题")
        )

        class BrokenDb:
            def get_session(self, session_id, **kwargs):
                raise RuntimeError("db down")

        hook = make_title_hook(lambda: fake_model, db=BrokenDb())
        session = SimpleNamespace(session_id="s1", session_data=None)
        run_output = SimpleNamespace(input=None, content="回复")
        hook(run_output=run_output, session=session)
        self.assertEqual(session.session_data["session_name"], "自动标题")

    def test_hook_does_not_read_db_when_memory_has_name(self) -> None:
        """内存里已有名字时直接返回，不再多读一次数据库。"""

        class SpyDb:
            def get_session(self, session_id, **kwargs):  # pragma: no cover
                raise AssertionError("内存已有名字时不应查库")

        hook = make_title_hook(
            lambda: SimpleNamespace(response=lambda messages: SimpleNamespace(content="不应调用")),
            db=SpyDb(),
        )
        session = SimpleNamespace(session_id="s1", session_data={"session_name": "内存里的名字"})
        run_output = SimpleNamespace(input=None, content="回复")
        hook(run_output=run_output, session=session)
        self.assertEqual(session.session_data["session_name"], "内存里的名字")

    def test_hook_db_read_uses_runs_limit(self) -> None:
        """回读只取 1 条 run，避免长会话每轮结束时全量读 runs。"""
        seen = {}

        class SpyDb:
            def get_session(self, session_id, **kwargs):
                seen.update(kwargs)
                return {"session_id": session_id, "session_data": {}}

        hook = make_title_hook(
            lambda: SimpleNamespace(response=lambda messages: SimpleNamespace(content="自动标题")),
            db=SpyDb(),
        )
        session = SimpleNamespace(session_id="s1", session_data=None)
        hook(run_output=SimpleNamespace(input=None, content="回复"), session=session)
        self.assertEqual(seen.get("runs_limit"), 1)


if __name__ == "__main__":
    unittest.main()


class DeriveSubSessionTitleTest(unittest.TestCase):
    def test_combines_parent_and_role(self) -> None:
        from app.session_title import derive_sub_session_title

        title = derive_sub_session_title("修复家庭电视状态页右侧安全区越界", "架构师")
        self.assertEqual(title, "修复家庭电视状态页右侧安全区越界（架构师）")

    def test_truncates_parent_to_keep_full_title_within_limit(self) -> None:
        from app.session_title import derive_sub_session_title

        parent = "安卓电视播放视频时按返回键要按两次才退出，需改成按一次就退出"
        title = derive_sub_session_title(parent, "开发工程师-A", max_len=30)
        self.assertLessEqual(len(title), 30)
        self.assertTrue(title.endswith("（开发工程师-A）"))

    def test_handles_empty_parts(self) -> None:
        from app.session_title import derive_sub_session_title

        self.assertEqual(derive_sub_session_title("", "架构师"), "架构师")
        self.assertEqual(derive_sub_session_title("父标题", ""), "父标题")
        self.assertEqual(derive_sub_session_title("", ""), "")


class BackfillUnnamedTest(unittest.TestCase):
    def test_backfill_unnamed_session_sets_title(self) -> None:
        from app.session_title import backfill_unnamed_sessions

        class FakeDb:
            def __init__(self):
                self.renamed = []
                self.sessions = [
                    {"session_id": "s1", "session_name": "", "session_type": "agent",
                     "runs": [{"run_input": "帮我修一下遥控器返回键", "content": "已经修好了，测试通过"}]}
                ]

            def get_sessions(self, **kwargs):
                return self.sessions

            def rename_session(self, session_id, session_type, session_name, **kwargs):
                self.renamed.append((session_id, session_name))

        class FakeModel:
            def response(self, messages):
                from types import SimpleNamespace
                return SimpleNamespace(content="修好遥控器返回键")

        db = FakeDb()
        changed = backfill_unnamed_sessions(db, lambda: FakeModel())
        self.assertEqual(changed, 1)
        self.assertEqual(db.renamed, [("s1", "修好遥控器返回键")])

    def test_backfill_skips_named_and_handles_empty_runs(self) -> None:
        from app.session_title import backfill_unnamed_sessions

        class FakeDb:
            def __init__(self):
                self.renamed = []
                self.sessions = [
                    {"session_id": "s1", "session_name": "已有名字", "runs": [{"run_input": "x", "content": "y"}]},
                    {"session_id": "s2", "session_name": "", "runs": []},
                ]

            def get_sessions(self, **kwargs):
                return self.sessions

            def rename_session(self, session_id, session_type, session_name, **kwargs):
                self.renamed.append((session_id, session_name))

        class FakeModel:
            def response(self, messages):  # pragma: no cover
                raise AssertionError("不应被调用")

        db = FakeDb()
        self.assertEqual(backfill_unnamed_sessions(db, lambda: FakeModel()), 0)
        self.assertEqual(db.renamed, [])
