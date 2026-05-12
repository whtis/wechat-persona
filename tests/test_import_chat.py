#!/usr/bin/env python3
"""
import_chat 单元测试

import_chat 是流程的入口：把异构数据源（SQLite/JSON/TXT）落到统一的
data/{contact_id}/messages.jsonl + data/contacts_index.json。下游所有
模块都假定这个落盘结构稳定，所以这里的测试主要锁三层不变量：
1. 解析层：parse_emoji_from_xml / _find_column / _slugify / detect_format
   这些纯函数的边界（缺字段、坏 XML、非常规扩展名）。
2. 过滤层：group chat / weixin / fmessage 不应进入数据集；msg_type ∈ {1, 47}
   才保留；空内容跳过。这些规则一旦悄悄回归，下游 persona 会被脏数据带偏。
3. 落盘层：_save_messages 的 append 去重（按 timestamp）+ 索引按 msg_count
   降序 + display_name 回退顺序（remark > nickname > contact_id）。

运行：python -m unittest tests.test_import_chat
"""

import io
import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from tools import import_chat
from tools.import_chat import (
    _find_column,
    _save_messages,
    _slugify,
    detect_format,
    import_from_json,
    import_from_sqlite,
    import_from_txt,
    parse_emoji_from_xml,
)


# ============================================================
# 纯函数：parse_emoji_from_xml
# ============================================================

class TestParseEmojiFromXml(unittest.TestCase):
    """parse_emoji_from_xml：从微信表情消息的 XML 中抽 productid 或 md5；
    任何解析失败都回退 '[表情]'"""

    def test_extracts_productid(self):
        xml = '<msg><emoji productid="abc123" /></msg>'
        self.assertEqual(parse_emoji_from_xml(xml), "[表情:abc123]")

    def test_falls_back_to_md5_when_no_productid(self):
        # productid 为空时取 md5
        xml = '<msg><emoji md5="deadbeef" /></msg>'
        self.assertEqual(parse_emoji_from_xml(xml), "[表情:deadbeef]")

    def test_productid_preferred_over_md5(self):
        xml = '<msg><emoji productid="pid" md5="mhash" /></msg>'
        self.assertEqual(parse_emoji_from_xml(xml), "[表情:pid]")

    def test_no_emoji_tag_returns_plain(self):
        # find 返回 None → 落到末尾 "[表情]"
        xml = '<msg><other /></msg>'
        self.assertEqual(parse_emoji_from_xml(xml), "[表情]")

    def test_invalid_xml_returns_plain(self):
        # ParseError 被吞掉
        self.assertEqual(parse_emoji_from_xml("not xml at all"), "[表情]")

    def test_empty_string_returns_plain(self):
        self.assertEqual(parse_emoji_from_xml(""), "[表情]")

    def test_emoji_without_attributes_returns_plain(self):
        # 既没 productid 也没 md5 → desc 为空 → "[表情]"
        xml = '<msg><emoji /></msg>'
        self.assertEqual(parse_emoji_from_xml(xml), "[表情]")


# ============================================================
# 纯函数：_find_column
# ============================================================

class TestFindColumn(unittest.TestCase):
    """_find_column：按候选名顺序在 columns 里找第一个匹配；都没有返 None"""

    def test_first_candidate_wins(self):
        # 候选顺序优先级 > 表中实际顺序
        self.assertEqual(_find_column(["b", "a"], ["a", "b"]), "a")

    def test_returns_none_when_no_match(self):
        self.assertIsNone(_find_column(["x", "y"], ["a", "b"]))

    def test_case_sensitive(self):
        # 该函数不做大小写归一，所以 "Name" 和 "name" 是两个 key
        self.assertIsNone(_find_column(["Name"], ["name"]))
        self.assertEqual(_find_column(["Name"], ["Name"]), "Name")

    def test_skips_to_second_candidate(self):
        self.assertEqual(_find_column(["b"], ["a", "b"]), "b")

    def test_empty_inputs(self):
        self.assertIsNone(_find_column([], ["a"]))
        self.assertIsNone(_find_column(["a"], []))


# ============================================================
# 纯函数：_slugify
# ============================================================

class TestSlugify(unittest.TestCase):
    """_slugify：保留中文/字母/数字/下划线，其他全替换成 _，再 strip _；
    完全为空时回退 'unknown'。这是 TXT 流程下生成 contact_id 的唯一来源，
    一旦输出变化就会和已有 data/ 目录失联"""

    def test_keeps_ascii_letters_and_digits(self):
        self.assertEqual(_slugify("abc123"), "abc123")

    def test_keeps_chinese(self):
        self.assertEqual(_slugify("小明"), "小明")

    def test_replaces_spaces_with_underscore(self):
        self.assertEqual(_slugify("a b c"), "a_b_c")

    def test_replaces_punctuation_with_underscore(self):
        self.assertEqual(_slugify("a.b@c"), "a_b_c")

    def test_strips_leading_trailing_underscores(self):
        # re.sub 后是 "_abc_"，strip 后 "abc"
        self.assertEqual(_slugify("@abc@"), "abc")

    def test_empty_string_becomes_unknown(self):
        self.assertEqual(_slugify(""), "unknown")

    def test_all_punctuation_becomes_unknown(self):
        # 全是非法字符 → 全变 _ → strip 后空 → "unknown"
        self.assertEqual(_slugify("@@@"), "unknown")

    def test_underscore_preserved(self):
        # \w 包含下划线
        self.assertEqual(_slugify("a_b"), "a_b")

    def test_mixed_chinese_and_ascii(self):
        # 正则 [^\w一-鿿-] 末尾的 "-" 是字符类里的字面量 → 连字符也被保留
        self.assertEqual(_slugify("张三-Alice"), "张三-Alice")

    def test_hyphen_preserved(self):
        # 锁住"连字符被保留"这条易被改坏的规则
        self.assertEqual(_slugify("a-b-c"), "a-b-c")


# ============================================================
# 纯函数：detect_format
# ============================================================

class TestDetectFormat(unittest.TestCase):
    """detect_format：先看扩展名（含 .csv 当 json），无识别扩展名时偷看
    SQLite magic header；其他一律 'unknown'"""

    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_detects_sqlite_by_extension(self):
        # 用扩展名判断时不需要文件真实存在
        self.assertEqual(detect_format("/x/y.db"), "sqlite")
        self.assertEqual(detect_format("/x/y.sqlite"), "sqlite")
        self.assertEqual(detect_format("/x/y.sqlite3"), "sqlite")

    def test_detects_json_by_extension(self):
        self.assertEqual(detect_format("/x/y.json"), "json")

    def test_detects_txt_by_extension(self):
        self.assertEqual(detect_format("/x/y.txt"), "txt")
        self.assertEqual(detect_format("/x/y.text"), "txt")

    def test_csv_treated_as_json(self):
        # 注释里写过：CSV 当 JSON 处理
        self.assertEqual(detect_format("/x/y.csv"), "json")

    def test_extension_check_is_case_insensitive(self):
        # suffix.lower() 后比对
        self.assertEqual(detect_format("/x/Y.JSON"), "json")
        self.assertEqual(detect_format("/x/Y.DB"), "sqlite")

    def test_unknown_extension_with_sqlite_magic_detected(self):
        # 没有可识别扩展名时偷看头 16 字节
        f = self.tmpdir / "weird.bin"
        f.write_bytes(b"SQLite format 3\x00rest of file ignored")
        self.assertEqual(detect_format(str(f)), "sqlite")

    def test_unknown_extension_without_magic_is_unknown(self):
        f = self.tmpdir / "weird.bin"
        f.write_bytes(b"just plain text content here")
        self.assertEqual(detect_format(str(f)), "unknown")

    def test_unknown_extension_unreadable_file_is_unknown(self):
        # 文件不存在 → open 抛错被吞 → unknown
        self.assertEqual(detect_format("/nonexistent/abc.bin"), "unknown")


# ============================================================
# import_from_sqlite —— 用真实临时 SQLite 跑端到端
# ============================================================

class TestImportFromSqlite(unittest.TestCase):
    """构造一个最小可用的 SQLite（Contact + MSG），跑 import_from_sqlite，
    校验过滤规则、表情解析、表名/字段名兼容、追加去重等"""

    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp())
        # 让落盘走临时目录
        self.patcher = mock.patch.object(import_chat, "DATA_DIR", self.tmpdir / "data")
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _make_db(
        self,
        rows: list,
        contact_rows: list | None = None,
        contact_table: str = "Contact",
        msg_table: str = "MSG",
    ) -> Path:
        """构造一个 SQLite 文件。rows 元素：(StrTalker, Content, CreateTime, IsSender, Type)"""
        db_path = self.tmpdir / "chat.db"
        conn = sqlite3.connect(str(db_path))
        cur = conn.cursor()
        cur.execute(
            f"CREATE TABLE {msg_table} "
            f"(StrTalker TEXT, Content TEXT, CreateTime INTEGER, IsSender INTEGER, Type INTEGER)"
        )
        cur.executemany(
            f"INSERT INTO {msg_table} VALUES (?, ?, ?, ?, ?)",
            rows,
        )
        if contact_rows is not None:
            cur.execute(
                f"CREATE TABLE {contact_table} (UserName TEXT, NickName TEXT, Remark TEXT)"
            )
            cur.executemany(
                f"INSERT INTO {contact_table} VALUES (?, ?, ?)", contact_rows
            )
        conn.commit()
        conn.close()
        return db_path

    def _run(self, db_path: Path, append: bool = False):
        buf = io.StringIO()
        with redirect_stdout(buf):
            result = import_from_sqlite(str(db_path), append=append)
        return result, buf.getvalue()

    def test_missing_db_exits(self):
        buf = io.StringIO()
        with redirect_stdout(buf), self.assertRaises(SystemExit) as cm:
            import_from_sqlite("/nonexistent/db.sqlite")
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("数据库文件不存在", buf.getvalue())

    def test_missing_msg_table_exits(self):
        # 只有 Contact 没有 MSG → 退出
        db_path = self.tmpdir / "chat.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute("CREATE TABLE Contact (UserName TEXT)")
        conn.commit()
        conn.close()
        buf = io.StringIO()
        with redirect_stdout(buf), self.assertRaises(SystemExit):
            import_from_sqlite(str(db_path))
        self.assertIn("未找到消息表", buf.getvalue())

    def test_imports_basic_text_message(self):
        db = self._make_db(
            rows=[("wxid_a", "你好", 1700000000, 0, 1)],
            contact_rows=[("wxid_a", "Alice", "小A")],
        )
        result, _ = self._run(db)
        # 落盘文件
        msg_file = (self.tmpdir / "data" / "wxid_a" / "messages.jsonl")
        self.assertTrue(msg_file.exists())
        lines = msg_file.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 1)
        msg = json.loads(lines[0])
        self.assertEqual(msg["content"], "你好")
        self.assertEqual(msg["msg_type"], "text")
        # 联系人索引带 nickname/remark
        idx = json.loads((self.tmpdir / "data" / "contacts_index.json").read_text(encoding="utf-8"))
        self.assertEqual(idx[0]["nickname"], "Alice")
        self.assertEqual(idx[0]["remark"], "小A")
        self.assertEqual(idx[0]["display_name"], "小A")  # remark 优先

    def test_filters_chatroom_messages(self):
        db = self._make_db(
            rows=[
                ("12345@chatroom", "群里发言", 1700000000, 0, 1),
                ("wxid_a", "正常消息", 1700000001, 0, 1),
            ]
        )
        self._run(db)
        # 群聊不应落盘
        self.assertFalse((self.tmpdir / "data" / "12345@chatroom").exists())
        self.assertTrue((self.tmpdir / "data" / "wxid_a" / "messages.jsonl").exists())

    def test_filters_system_talkers(self):
        # weixin / fmessage 开头的 talker 是系统消息源
        db = self._make_db(
            rows=[
                ("weixin", "系统通知", 1700000000, 0, 1),
                ("fmessage", "好友请求", 1700000001, 0, 1),
                ("wxid_real", "真消息", 1700000002, 0, 1),
            ]
        )
        self._run(db)
        self.assertFalse((self.tmpdir / "data" / "weixin").exists())
        self.assertFalse((self.tmpdir / "data" / "fmessage").exists())
        self.assertTrue((self.tmpdir / "data" / "wxid_real").exists())

    def test_filters_empty_content(self):
        db = self._make_db(
            rows=[
                ("wxid_a", "", 1700000000, 0, 1),
                ("wxid_a", "   ", 1700000001, 0, 1),
                ("wxid_a", "有内容", 1700000002, 0, 1),
            ]
        )
        self._run(db)
        msg_file = self.tmpdir / "data" / "wxid_a" / "messages.jsonl"
        lines = msg_file.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0])["content"], "有内容")

    def test_emoji_messages_get_xml_parsed(self):
        emoji_xml = '<msg><emoji productid="happy" /></msg>'
        db = self._make_db(rows=[("wxid_a", emoji_xml, 1700000000, 0, 47)])
        self._run(db)
        msg = json.loads((self.tmpdir / "data" / "wxid_a" / "messages.jsonl").read_text(encoding="utf-8").strip())
        self.assertEqual(msg["content"], "[表情:happy]")
        self.assertEqual(msg["msg_type"], "emoji")

    def test_type_filter_skips_non_text_non_emoji(self):
        # type=1 文本，47 表情，其它（图片/语音/视频）应在 SQL 层过滤
        db = self._make_db(
            rows=[
                ("wxid_a", "文本", 1700000000, 0, 1),
                ("wxid_a", "图片占位", 1700000001, 0, 3),
                ("wxid_a", "语音占位", 1700000002, 0, 34),
            ]
        )
        self._run(db)
        lines = (self.tmpdir / "data" / "wxid_a" / "messages.jsonl").read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0])["content"], "文本")

    def test_sorts_messages_by_timestamp(self):
        # SQL 已经 ORDER BY 了，这里再 verify 落盘也是有序
        db = self._make_db(
            rows=[
                ("wxid_a", "B", 1700000002, 0, 1),
                ("wxid_a", "A", 1700000001, 0, 1),
                ("wxid_a", "C", 1700000003, 0, 1),
            ]
        )
        self._run(db)
        lines = (self.tmpdir / "data" / "wxid_a" / "messages.jsonl").read_text(encoding="utf-8").strip().splitlines()
        contents = [json.loads(l)["content"] for l in lines]
        self.assertEqual(contents, ["A", "B", "C"])

    def test_alternate_table_names_recognized(self):
        # 用 'message' / 'contact' 小写表名，仍应被识别
        db = self._make_db(
            rows=[("wxid_a", "x", 1700000000, 0, 1)],
            contact_rows=[("wxid_a", "Alice", "")],
            msg_table="message",
            contact_table="contact",
        )
        self._run(db)
        self.assertTrue((self.tmpdir / "data" / "wxid_a" / "messages.jsonl").exists())

    def test_append_mode_dedupes_by_timestamp(self):
        # 第一次导入：两条
        db1 = self._make_db(
            rows=[
                ("wxid_a", "旧1", 1700000001, 0, 1),
                ("wxid_a", "旧2", 1700000002, 0, 1),
            ]
        )
        self._run(db1)
        # 第二次导入：和上一次有重叠 timestamp，且加了一条新的
        db2_path = self.tmpdir / "chat2.db"
        conn = sqlite3.connect(str(db2_path))
        cur = conn.cursor()
        cur.execute(
            "CREATE TABLE MSG (StrTalker TEXT, Content TEXT, CreateTime INTEGER, IsSender INTEGER, Type INTEGER)"
        )
        cur.executemany(
            "INSERT INTO MSG VALUES (?, ?, ?, ?, ?)",
            [
                ("wxid_a", "旧2-重复", 1700000002, 0, 1),  # 同 ts 应被去重
                ("wxid_a", "新3", 1700000003, 0, 1),
            ],
        )
        conn.commit()
        conn.close()
        self._run(db2_path, append=True)
        lines = (self.tmpdir / "data" / "wxid_a" / "messages.jsonl").read_text(encoding="utf-8").strip().splitlines()
        # 去重后应是 旧1 / 旧2 / 新3 — 不会包含"旧2-重复"
        contents = [json.loads(l)["content"] for l in lines]
        self.assertEqual(contents, ["旧1", "旧2", "新3"])

    def test_returns_summary_dict(self):
        db = self._make_db(rows=[("wxid_a", "hi", 1700000000, 0, 1)])
        result, _ = self._run(db)
        self.assertIn("contacts", result)
        self.assertIn("data_dir", result)
        self.assertEqual(len(result["contacts"]), 1)


# ============================================================
# import_from_json
# ============================================================

class TestImportFromJson(unittest.TestCase):
    """JSON 入口支持两种结构：扁平消息列表 / 按联系人分组字典。
    两种结构都要做 type 过滤、空内容过滤、群聊过滤"""

    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp())
        self.patcher = mock.patch.object(import_chat, "DATA_DIR", self.tmpdir / "data")
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _write(self, payload) -> Path:
        p = self.tmpdir / "chat.json"
        p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return p

    def _run(self, p: Path, append: bool = False):
        buf = io.StringIO()
        with redirect_stdout(buf):
            result = import_from_json(str(p), append=append)
        return result, buf.getvalue()

    def test_missing_file_exits(self):
        buf = io.StringIO()
        with redirect_stdout(buf), self.assertRaises(SystemExit):
            import_from_json("/nonexistent/file.json")
        self.assertIn("JSON 文件不存在", buf.getvalue())

    def test_list_format_basic(self):
        p = self._write([
            {"talker": "wxid_a", "content": "你好", "timestamp": 1700000000, "isSender": 0, "type": 1},
        ])
        self._run(p)
        msg = json.loads((self.tmpdir / "data" / "wxid_a" / "messages.jsonl").read_text(encoding="utf-8").strip())
        self.assertEqual(msg["content"], "你好")
        self.assertEqual(msg["msg_type"], "text")

    def test_list_format_field_aliases(self):
        # sender/message/createTime/is_sender/msgType 都该被识别
        p = self._write([
            {"sender": "wxid_a", "message": "hey", "createTime": 1700000001, "is_sender": 1, "msgType": 1},
        ])
        self._run(p)
        msg = json.loads((self.tmpdir / "data" / "wxid_a" / "messages.jsonl").read_text(encoding="utf-8").strip())
        self.assertEqual(msg["content"], "hey")
        self.assertEqual(msg["is_sender"], 1)

    def test_list_format_filters_non_text_type(self):
        # 只保留 1 / 47
        p = self._write([
            {"talker": "wxid_a", "content": "文本", "timestamp": 1700000001, "type": 1},
            {"talker": "wxid_a", "content": "图片", "timestamp": 1700000002, "type": 3},
        ])
        self._run(p)
        lines = (self.tmpdir / "data" / "wxid_a" / "messages.jsonl").read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0])["content"], "文本")

    def test_list_format_filters_empty_content(self):
        p = self._write([
            {"talker": "wxid_a", "content": "", "timestamp": 1700000001, "type": 1},
            {"talker": "wxid_a", "content": "ok", "timestamp": 1700000002, "type": 1},
        ])
        self._run(p)
        lines = (self.tmpdir / "data" / "wxid_a" / "messages.jsonl").read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 1)

    def test_list_format_filters_chatroom(self):
        p = self._write([
            {"talker": "123@chatroom", "content": "群消息", "timestamp": 1700000001, "type": 1},
            {"talker": "wxid_a", "content": "私聊", "timestamp": 1700000002, "type": 1},
        ])
        self._run(p)
        self.assertFalse((self.tmpdir / "data" / "123@chatroom").exists())
        self.assertTrue((self.tmpdir / "data" / "wxid_a").exists())

    def test_list_format_captures_nickname_on_first_seen(self):
        # 第一次见到 talker 时记录 nickName
        p = self._write([
            {"talker": "wxid_a", "content": "hi", "timestamp": 1700000001,
             "type": 1, "nickName": "Alice", "remark": "小A"},
            {"talker": "wxid_a", "content": "again", "timestamp": 1700000002, "type": 1},
        ])
        self._run(p)
        idx = json.loads((self.tmpdir / "data" / "contacts_index.json").read_text(encoding="utf-8"))
        entry = next(e for e in idx if e["contact_id"] == "wxid_a")
        self.assertEqual(entry["nickname"], "Alice")
        self.assertEqual(entry["remark"], "小A")

    def test_dict_format_with_messages_field(self):
        # {contact_id: {messages: [...], info: {...}}}
        p = self._write({
            "wxid_a": {
                "info": {"nickName": "Alice"},
                "messages": [
                    {"content": "hi", "timestamp": 1700000001, "type": 1},
                ],
            }
        })
        self._run(p)
        msg = json.loads((self.tmpdir / "data" / "wxid_a" / "messages.jsonl").read_text(encoding="utf-8").strip())
        self.assertEqual(msg["content"], "hi")

    def test_dict_format_with_list_value(self):
        # {contact_id: [{...}, ...]}  — value 直接是消息列表
        p = self._write({
            "wxid_b": [
                {"content": "yo", "timestamp": 1700000001, "type": 1},
            ]
        })
        self._run(p)
        self.assertTrue((self.tmpdir / "data" / "wxid_b" / "messages.jsonl").exists())

    def test_dict_format_skips_non_dict_non_list_values(self):
        # value 既不是 dict 也不是 list → continue
        p = self._write({
            "wxid_a": "我是字符串",
            "wxid_b": [{"content": "ok", "timestamp": 1, "type": 1}],
        })
        self._run(p)
        self.assertFalse((self.tmpdir / "data" / "wxid_a").exists())
        self.assertTrue((self.tmpdir / "data" / "wxid_b").exists())


# ============================================================
# import_from_txt
# ============================================================

class TestImportFromTxt(unittest.TestCase):
    """TXT 入口：每条消息以"时间 + 发送者"开头，正文换行累积。
    contact_id 由文件名 _slugify 得到；'我'/'Me'/'me' → is_sender=1"""

    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp())
        self.patcher = mock.patch.object(import_chat, "DATA_DIR", self.tmpdir / "data")
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _write(self, content: str, filename: str = "张三.txt") -> Path:
        p = self.tmpdir / filename
        p.write_text(content, encoding="utf-8")
        return p

    def _run(self, p: Path):
        buf = io.StringIO()
        with redirect_stdout(buf):
            result = import_from_json  # not used
            result = import_from_txt(str(p))
        return result, buf.getvalue()

    def test_missing_file_exits(self):
        buf = io.StringIO()
        with redirect_stdout(buf), self.assertRaises(SystemExit):
            import_from_txt("/nonexistent/x.txt")
        self.assertIn("TXT 文件不存在", buf.getvalue())

    def test_parses_basic_two_messages(self):
        content = (
            "2024-01-15 20:30:15 张三\n"
            "你好啊\n"
            "\n"
            "2024-01-15 20:30:20 我\n"
            "你好！\n"
        )
        p = self._write(content)
        self._run(p)
        msg_file = self.tmpdir / "data" / "张三" / "messages.jsonl"
        self.assertTrue(msg_file.exists())
        msgs = [json.loads(l) for l in msg_file.read_text(encoding="utf-8").strip().splitlines()]
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[0]["content"], "你好啊")
        self.assertEqual(msgs[0]["is_sender"], 0)
        self.assertEqual(msgs[1]["content"], "你好！")
        self.assertEqual(msgs[1]["is_sender"], 1)  # "我" → 1

    def test_me_alias_recognized(self):
        # "Me" 也是自己
        content = "2024-01-15 20:30:15 Me\n我说的\n"
        p = self._write(content)
        self._run(p)
        msg = json.loads(
            (self.tmpdir / "data" / "张三" / "messages.jsonl").read_text(encoding="utf-8").strip()
        )
        self.assertEqual(msg["is_sender"], 1)

    def test_multiline_content_accumulated(self):
        # 一条消息可以跨多行，直到下一个 header 或文件结束
        content = (
            "2024-01-15 20:30:15 张三\n"
            "第一行\n"
            "第二行\n"
            "第三行\n"
        )
        p = self._write(content)
        self._run(p)
        msg = json.loads(
            (self.tmpdir / "data" / "张三" / "messages.jsonl").read_text(encoding="utf-8").strip()
        )
        self.assertEqual(msg["content"], "第一行\n第二行\n第三行")

    def test_bracketed_header_format_supported(self):
        # 正则也接受 [2024-01-15 20:30:15] 张三:
        content = "[2024-01-15 20:30:15] 张三:\n问个问题\n"
        p = self._write(content)
        self._run(p)
        msg_file = self.tmpdir / "data" / "张三" / "messages.jsonl"
        self.assertTrue(msg_file.exists())

    def test_contact_id_slugified_from_filename(self):
        # 文件名含特殊字符 → _slugify
        content = "2024-01-15 20:30:15 用户\nhi\n"
        p = self._write(content, filename="张三 @家.txt")
        self._run(p)
        # 文件 stem "张三 @家" → "张三__家" → strip "_" → "张三__家"
        self.assertTrue((self.tmpdir / "data" / "张三__家").exists())

    def test_empty_file_yields_no_messages(self):
        p = self._write("")
        self._run(p)
        # 没有任何消息 → 不写联系人目录，索引为空
        idx = json.loads((self.tmpdir / "data" / "contacts_index.json").read_text(encoding="utf-8"))
        self.assertEqual(idx, [])


# ============================================================
# _save_messages —— 索引排序、display_name 回退、追加合并
# ============================================================

class TestSaveMessages(unittest.TestCase):
    """_save_messages：消息按 timestamp 排序写入 messages.jsonl；
    contacts_index.json 按 msg_count 降序；display_name 回退 remark > nickname > contact_id"""

    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp())
        self.patcher = mock.patch.object(import_chat, "DATA_DIR", self.tmpdir / "data")
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _make_msg(self, ts: int, content: str = "x", is_sender: int = 0) -> dict:
        return {"timestamp": ts, "is_sender": is_sender, "content": content, "msg_type": "text"}

    def _run(self, by_contact: dict, contacts: dict, append: bool = False):
        buf = io.StringIO()
        with redirect_stdout(buf):
            result = _save_messages(by_contact, contacts, append=append)
        return result, buf.getvalue()

    def test_contacts_sorted_by_msg_count_desc(self):
        by_contact = {
            "wxid_few": [self._make_msg(1)],
            "wxid_many": [self._make_msg(1), self._make_msg(2), self._make_msg(3)],
            "wxid_mid": [self._make_msg(1), self._make_msg(2)],
        }
        self._run(by_contact, {})
        idx = json.loads((self.tmpdir / "data" / "contacts_index.json").read_text(encoding="utf-8"))
        self.assertEqual([c["contact_id"] for c in idx], ["wxid_many", "wxid_mid", "wxid_few"])

    def test_display_name_prefers_remark_over_nickname(self):
        contacts = {"wxid_a": {"nickname": "Alice", "remark": "小A"}}
        self._run({"wxid_a": [self._make_msg(1)]}, contacts)
        idx = json.loads((self.tmpdir / "data" / "contacts_index.json").read_text(encoding="utf-8"))
        self.assertEqual(idx[0]["display_name"], "小A")

    def test_display_name_falls_back_to_nickname(self):
        contacts = {"wxid_a": {"nickname": "Alice", "remark": ""}}
        self._run({"wxid_a": [self._make_msg(1)]}, contacts)
        idx = json.loads((self.tmpdir / "data" / "contacts_index.json").read_text(encoding="utf-8"))
        self.assertEqual(idx[0]["display_name"], "Alice")

    def test_display_name_falls_back_to_contact_id_when_no_info(self):
        # contacts 完全没这个 id 的信息
        self._run({"wxid_a": [self._make_msg(1)]}, {})
        idx = json.loads((self.tmpdir / "data" / "contacts_index.json").read_text(encoding="utf-8"))
        self.assertEqual(idx[0]["display_name"], "wxid_a")

    def test_their_msg_count_excludes_self_messages(self):
        # is_sender=1 是自己发的；their_msg_count 只数对方
        by_contact = {"wxid_a": [
            self._make_msg(1, is_sender=0),
            self._make_msg(2, is_sender=0),
            self._make_msg(3, is_sender=1),
        ]}
        self._run(by_contact, {})
        idx = json.loads((self.tmpdir / "data" / "contacts_index.json").read_text(encoding="utf-8"))
        self.assertEqual(idx[0]["msg_count"], 3)
        self.assertEqual(idx[0]["their_msg_count"], 2)

    def test_messages_written_sorted_by_timestamp(self):
        by_contact = {"wxid_a": [
            self._make_msg(3, "C"),
            self._make_msg(1, "A"),
            self._make_msg(2, "B"),
        ]}
        self._run(by_contact, {})
        lines = (self.tmpdir / "data" / "wxid_a" / "messages.jsonl").read_text(encoding="utf-8").strip().splitlines()
        contents = [json.loads(l)["content"] for l in lines]
        self.assertEqual(contents, ["A", "B", "C"])

    def test_skips_contacts_with_no_messages(self):
        # 空 list 的 contact 不写文件、不进索引
        self._run({"wxid_empty": [], "wxid_a": [self._make_msg(1)]}, {})
        self.assertFalse((self.tmpdir / "data" / "wxid_empty").exists())
        idx = json.loads((self.tmpdir / "data" / "contacts_index.json").read_text(encoding="utf-8"))
        self.assertEqual(len(idx), 1)
        self.assertEqual(idx[0]["contact_id"], "wxid_a")

    def test_append_preserves_existing_contact_not_in_new_batch(self):
        # 先有 A，再追加只含 B 的新数据 → 索引里既有 A 也有 B
        self._run({"wxid_a": [self._make_msg(1, "old")]}, {})
        self._run({"wxid_b": [self._make_msg(2, "new")]}, {}, append=True)
        idx = json.loads((self.tmpdir / "data" / "contacts_index.json").read_text(encoding="utf-8"))
        ids = {c["contact_id"] for c in idx}
        self.assertEqual(ids, {"wxid_a", "wxid_b"})

    def test_append_merges_messages_dedupe_by_timestamp(self):
        # 先 ts=1,2；追加 ts=2(重复),3 → 应为 1,2,3
        self._run({"wxid_a": [self._make_msg(1, "A"), self._make_msg(2, "B")]}, {})
        self._run({"wxid_a": [self._make_msg(2, "B-dup"), self._make_msg(3, "C")]}, {}, append=True)
        lines = (self.tmpdir / "data" / "wxid_a" / "messages.jsonl").read_text(encoding="utf-8").strip().splitlines()
        contents = [json.loads(l)["content"] for l in lines]
        self.assertEqual(contents, ["A", "B", "C"])

    def test_first_last_msg_dates_match_timestamps(self):
        # 1700006400 = 2023-11-15 00:00:00 UTC（按本地时区会有偏差，所以只校验存在）
        by_contact = {"wxid_a": [self._make_msg(1700000000), self._make_msg(1700100000)]}
        self._run(by_contact, {})
        idx = json.loads((self.tmpdir / "data" / "contacts_index.json").read_text(encoding="utf-8"))
        entry = idx[0]
        self.assertEqual(entry["first_msg_time"], 1700000000)
        self.assertEqual(entry["last_msg_time"], 1700100000)
        # 日期串就是 strftime 出来的，长度固定 10
        self.assertEqual(len(entry["first_msg_date"]), 10)
        self.assertEqual(len(entry["last_msg_date"]), 10)


if __name__ == "__main__":
    unittest.main()
