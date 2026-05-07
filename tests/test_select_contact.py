#!/usr/bin/env python3
"""
select_contact 单元测试

select_contact 是 import → analyze → gen 流程之间的"导航层"：负责把
contacts_index.json 翻译成可搜索、可预览、可选定的交互界面，并把结果
contact_id 喂给后续工具。这里的回归基线主要锁两件事：
1. search_contacts 的字段匹配（昵称/备注/display_name/contact_id 都要
   命中，且大小写不敏感、缺字段不崩）——后续 run.py 的 --search 直跳
   逻辑依赖这个函数的语义稳定。
2. 交互流程（display_contacts / preview_contact）的输入分支：q 退出、
   非法序号继续、翻页边界、搜索递归、确认默认 yes 等——这些没有显式
   返回值检查，很容易被改坏后悄悄回归。

运行：python -m unittest tests.test_select_contact
"""

import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from tools import select_contact
from tools.select_contact import (
    display_contacts,
    load_contacts_index,
    preview_contact,
    search_contacts,
)


def make_contact(
    contact_id: str = "wxid_001",
    nickname: str = "",
    remark: str = "",
    display_name: str = "",
    msg_count: int = 100,
    their_msg_count: int = 50,
    first_msg_date: str = "2024-01-01",
    last_msg_date: str = "2024-12-31",
) -> dict:
    """构造一条测试联系人记录"""
    return {
        "contact_id": contact_id,
        "nickname": nickname,
        "remark": remark,
        "display_name": display_name or remark or nickname or contact_id,
        "msg_count": msg_count,
        "their_msg_count": their_msg_count,
        "first_msg_date": first_msg_date,
        "last_msg_date": last_msg_date,
    }


class TestSearchContacts(unittest.TestCase):
    """search_contacts：在 nickname / remark / display_name / contact_id 四个
    字段做大小写不敏感的子串匹配，缺字段时不应崩溃"""

    def setUp(self):
        self.contacts = [
            make_contact(contact_id="wxid_alice", nickname="Alice", remark="同事小A"),
            make_contact(contact_id="wxid_bob", nickname="Bob", remark="发小老B"),
            make_contact(contact_id="wxid_carol", nickname="Carol", remark=""),
        ]

    def test_empty_keyword_matches_all(self):
        # 空 keyword 经 lower 后还是 ""，"" in any string == True
        results = search_contacts(self.contacts, "")
        self.assertEqual(len(results), 3)

    def test_match_by_nickname(self):
        results = search_contacts(self.contacts, "alice")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["contact_id"], "wxid_alice")

    def test_match_by_remark(self):
        results = search_contacts(self.contacts, "同事")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["contact_id"], "wxid_alice")

    def test_match_by_display_name(self):
        # display_name 单独作为字段被 join 到搜索串里
        c = make_contact(contact_id="wxid_x", display_name="独立显示名")
        results = search_contacts([c], "独立显示")
        self.assertEqual(len(results), 1)

    def test_match_by_contact_id(self):
        results = search_contacts(self.contacts, "wxid_bob")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["nickname"], "Bob")

    def test_case_insensitive(self):
        # 关键词和 searchable 都被 .lower() 处理
        results = search_contacts(self.contacts, "ALICE")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["nickname"], "Alice")

    def test_no_match_returns_empty(self):
        self.assertEqual(search_contacts(self.contacts, "不存在的人"), [])

    def test_partial_substring_match(self):
        results = search_contacts(self.contacts, "carol")
        self.assertEqual(len(results), 1)

    def test_missing_optional_fields_does_not_crash(self):
        # nickname / remark / display_name 缺失时用 .get(field, "") 兜底
        sparse = [{"contact_id": "wxid_only_id"}]
        results = search_contacts(sparse, "only_id")
        self.assertEqual(len(results), 1)

    def test_returns_results_in_input_order(self):
        # 依赖输入顺序遍历，不重排
        results = search_contacts(self.contacts, "wxid")
        self.assertEqual(
            [c["contact_id"] for c in results],
            ["wxid_alice", "wxid_bob", "wxid_carol"],
        )

    def test_chinese_substring_match(self):
        # 中文不会被 .lower() 改变
        results = search_contacts(self.contacts, "老B")
        # 注意：search 内部对 keyword 也 .lower()，但中文不变；
        # searchable 串里 "发小老B" 经 lower 变成 "发小老b"，
        # keyword "老B" 经 lower 变 "老b" → 仍命中
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["contact_id"], "wxid_bob")


class TestLoadContactsIndex(unittest.TestCase):
    """load_contacts_index：data/contacts_index.json 缺失时直接 sys.exit，
    存在时返回原 JSON 数组"""

    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp())
        self.patcher = mock.patch.object(select_contact, "DATA_DIR", self.tmpdir)
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_missing_index_exits(self):
        # 文件不存在 → 提示并 sys.exit(1)
        buf = io.StringIO()
        with redirect_stdout(buf), self.assertRaises(SystemExit) as cm:
            load_contacts_index()
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("联系人索引不存在", buf.getvalue())

    def test_loads_valid_json_array(self):
        data = [make_contact(contact_id="wxid_test")]
        (self.tmpdir / "contacts_index.json").write_text(
            json.dumps(data, ensure_ascii=False), encoding="utf-8"
        )
        result = load_contacts_index()
        self.assertEqual(result, data)

    def test_loads_empty_array(self):
        # 空数组合法（不是 None），后续 select_contact_interactive 会处理"为空"
        (self.tmpdir / "contacts_index.json").write_text("[]", encoding="utf-8")
        self.assertEqual(load_contacts_index(), [])


class TestPreviewContact(unittest.TestCase):
    """preview_contact：渲染联系人详情 + 加载样例消息，最后用 input() 让用户
    确认。返回值表示是否选定（y/yes/空字符串都是 True，其他都是 False）"""

    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp())
        self.patcher = mock.patch.object(select_contact, "DATA_DIR", self.tmpdir)
        self.patcher.start()
        self.contact = make_contact(
            contact_id="wxid_test",
            display_name="测试用户",
            nickname="Test",
            remark="测试",
            msg_count=300,
            their_msg_count=150,
        )

    def tearDown(self):
        self.patcher.stop()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _run(self, user_input: str) -> tuple[bool, str]:
        buf = io.StringIO()
        with redirect_stdout(buf), mock.patch("builtins.input", return_value=user_input):
            confirmed = preview_contact(self.contact)
        return confirmed, buf.getvalue()

    def test_confirm_y_returns_true(self):
        confirmed, _ = self._run("y")
        self.assertTrue(confirmed)

    def test_confirm_yes_returns_true(self):
        confirmed, _ = self._run("yes")
        self.assertTrue(confirmed)

    def test_empty_input_defaults_to_yes(self):
        # 直接回车 → 空串 → confirm in ("y","yes","") → True
        confirmed, _ = self._run("")
        self.assertTrue(confirmed)

    def test_uppercase_y_returns_true(self):
        # 输入经过 .lower() 处理
        confirmed, _ = self._run("Y")
        self.assertTrue(confirmed)

    def test_n_returns_false(self):
        confirmed, _ = self._run("n")
        self.assertFalse(confirmed)

    def test_arbitrary_input_returns_false(self):
        # 只有 y/yes/"" 算确认，其他统统拒绝
        confirmed, _ = self._run("maybe")
        self.assertFalse(confirmed)

    def test_handles_missing_messages_file_gracefully(self):
        # messages.jsonl 不存在时不应抛错，仍正常返回确认结果
        confirmed, output = self._run("y")
        self.assertTrue(confirmed)
        # 不会渲染"对方最近消息示例"这一段
        self.assertNotIn("对方最近消息示例", output)

    def test_displays_last_five_their_messages(self):
        # 写 7 条对方消息 + 2 条自己的；只有最后 5 条对方消息会被显示
        msg_dir = self.tmpdir / self.contact["contact_id"]
        msg_dir.mkdir()
        msgs = []
        for i in range(7):
            msgs.append({"is_sender": 0, "content": f"对方消息{i}", "timestamp": 1700000000 + i})
        msgs.append({"is_sender": 1, "content": "我说的", "timestamp": 1700000100})
        (msg_dir / "messages.jsonl").write_text(
            "\n".join(json.dumps(m, ensure_ascii=False) for m in msgs) + "\n",
            encoding="utf-8",
        )
        _, output = self._run("y")
        self.assertIn("对方最近消息示例", output)
        # 最后 5 条对方消息：索引 2-6
        self.assertIn("对方消息6", output)
        self.assertIn("对方消息2", output)
        # 不应显示更早的
        self.assertNotIn("对方消息1", output)
        # 不应显示自己的消息
        self.assertNotIn("我说的", output)

    def test_long_message_truncated_with_ellipsis(self):
        # 内容 > 50 字符时截断到 50 + "..."
        msg_dir = self.tmpdir / self.contact["contact_id"]
        msg_dir.mkdir()
        long_content = "啊" * 60  # 60 字 > 50 阈值
        (msg_dir / "messages.jsonl").write_text(
            json.dumps({"is_sender": 0, "content": long_content, "timestamp": 1700000000}) + "\n",
            encoding="utf-8",
        )
        _, output = self._run("y")
        # 截断后的 50 字 + "..." 应出现在输出
        self.assertIn("啊" * 50 + "...", output)
        # 完整 60 字不会原样出现
        self.assertNotIn("啊" * 60, output)

    def test_quality_warning_when_their_msgs_below_50(self):
        # their_msg_count < 50 → 提示"质量可能较低"
        self.contact["their_msg_count"] = 30
        msg_dir = self.tmpdir / self.contact["contact_id"]
        msg_dir.mkdir()
        (msg_dir / "messages.jsonl").write_text("", encoding="utf-8")
        _, output = self._run("y")
        self.assertIn("质量可能较低", output)

    def test_quality_basic_when_their_msgs_50_to_200(self):
        self.contact["their_msg_count"] = 100
        msg_dir = self.tmpdir / self.contact["contact_id"]
        msg_dir.mkdir()
        (msg_dir / "messages.jsonl").write_text("", encoding="utf-8")
        _, output = self._run("y")
        self.assertIn("基础 persona", output)

    def test_quality_high_when_their_msgs_above_200(self):
        self.contact["their_msg_count"] = 500
        msg_dir = self.tmpdir / self.contact["contact_id"]
        msg_dir.mkdir()
        (msg_dir / "messages.jsonl").write_text("", encoding="utf-8")
        _, output = self._run("y")
        self.assertIn("高质量 persona", output)


class TestDisplayContacts(unittest.TestCase):
    """display_contacts：分页 + 命令式交互的核心循环。返回值是用户最终选定
    的联系人；q 直接 sys.exit。"""

    def setUp(self):
        # 25 个联系人，page_size=10 → 3 页
        self.contacts = [
            make_contact(contact_id=f"wxid_{i:02d}", nickname=f"用户{i:02d}", msg_count=i * 10)
            for i in range(25)
        ]

    def _run(self, inputs: list, contacts=None, page_size: int = 10):
        buf = io.StringIO()
        with redirect_stdout(buf), mock.patch("builtins.input", side_effect=inputs):
            try:
                result = display_contacts(contacts or self.contacts, page_size)
            except SystemExit as e:
                return e, buf.getvalue()
        return result, buf.getvalue()

    def test_quit_exits_with_code_zero(self):
        result, _ = self._run(["q"])
        self.assertIsInstance(result, SystemExit)
        self.assertEqual(result.code, 0)

    def test_quit_uppercase_also_exits(self):
        # input 被 .lower() 后 "Q" 等同 "q"
        result, _ = self._run(["Q"])
        self.assertIsInstance(result, SystemExit)

    def test_select_valid_index_returns_contact(self):
        # 选第 1 个 → 返回 contacts[0]
        result, _ = self._run(["1"])
        self.assertEqual(result["contact_id"], "wxid_00")

    def test_select_last_index_returns_correct_contact(self):
        # 第 25 个 → contacts[24]
        result, _ = self._run(["25"])
        self.assertEqual(result["contact_id"], "wxid_24")

    def test_invalid_index_zero_continues_then_quit(self):
        # "0" → idx=-1 → 不在 [0,total) → 提示无效 → 继续 → 然后 q
        result, output = self._run(["0", "q"])
        self.assertIsInstance(result, SystemExit)
        self.assertIn("无效序号", output)

    def test_invalid_index_too_large_continues(self):
        # "99" 超出 25 → 无效 → 继续 → q
        result, output = self._run(["99", "q"])
        self.assertIsInstance(result, SystemExit)
        self.assertIn("无效序号", output)

    def test_unknown_command_continues(self):
        result, output = self._run(["xyz", "q"])
        self.assertIsInstance(result, SystemExit)
        self.assertIn("无效输入", output)

    def test_pagination_next_then_select(self):
        # n 翻到第 2 页（覆盖 10-19），选 "11" → contacts[10]
        result, _ = self._run(["n", "11"])
        self.assertEqual(result["contact_id"], "wxid_10")

    def test_pagination_next_at_last_page_warns(self):
        # 3 页一共，n n n → 第 4 次 n 应该被拒绝并提示
        result, output = self._run(["n", "n", "n", "q"], page_size=10)
        self.assertIsInstance(result, SystemExit)
        self.assertIn("已是最后一页", output)

    def test_pagination_prev_at_first_page_warns(self):
        # 第 1 页直接按 p → 提示
        result, output = self._run(["p", "q"])
        self.assertIsInstance(result, SystemExit)
        self.assertIn("已是第一页", output)

    def test_pagination_next_then_prev_back(self):
        # n 到第 2 页，p 回到第 1 页，选 "1" → contacts[0]
        result, _ = self._run(["n", "p", "1"])
        self.assertEqual(result["contact_id"], "wxid_00")

    def test_search_with_match_recurses_into_filtered_list(self):
        # s → 输入关键词 "用户05" → 命中 1 条 → 递归进入新的 display_contacts
        # 在递归层选 "1" → 返回唯一匹配
        result, output = self._run(["s", "用户05", "1"])
        self.assertEqual(result["contact_id"], "wxid_05")
        self.assertIn("找到 1 个结果", output)

    def test_search_no_match_continues_in_outer_loop(self):
        # s → 不匹配的关键词 → 提示未找到 → 留在外层循环 → q
        result, output = self._run(["s", "肯定不存在", "q"])
        self.assertIsInstance(result, SystemExit)
        self.assertIn("未找到", output)

    def test_search_empty_keyword_skips_search(self):
        # s → 直接回车 → keyword 为空 → if keyword 短路 → 留在外层循环 → q
        result, _ = self._run(["s", "", "q"])
        self.assertIsInstance(result, SystemExit)


if __name__ == "__main__":
    unittest.main()
