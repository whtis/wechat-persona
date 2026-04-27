#!/usr/bin/env python3
"""
privacy_filter 单元测试

验证 PII 正则的边界行为：能匹配真 PII，不误伤普通文本。
项目核心原则「隐私第一」要求过滤必须可靠 —— 这些用例就是该原则的回归基线。

运行：python -m unittest tests.test_privacy_filter
"""

import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from tools.privacy_filter import (
    filter_message,
    filter_messages,
    load_blocked_words,
)


class TestPhonePattern(unittest.TestCase):
    """手机号过滤：13800138000 / 138-0013-8000 / 138 0013 8000"""

    def test_plain_11_digit(self):
        out, stats = filter_message("我电话 13800138000 打过来")
        self.assertIn("[手机号]", out)
        self.assertNotIn("13800138000", out)
        self.assertEqual(stats.get("phone"), 1)

    def test_with_dashes(self):
        out, stats = filter_message("联系 138-0013-8000")
        self.assertIn("[手机号]", out)
        self.assertEqual(stats.get("phone"), 1)

    def test_with_spaces(self):
        out, stats = filter_message("打 138 0013 8000")
        self.assertIn("[手机号]", out)

    def test_invalid_prefix_not_matched(self):
        # 12 开头不是合法手机号前缀
        out, stats = filter_message("订单号 12800138000")
        self.assertNotIn("[手机号]", out)
        self.assertNotIn("phone", stats)

    def test_embedded_in_longer_digit_string_not_matched(self):
        # 前后被数字包裹时不应误匹配
        out, _ = filter_message("流水号 0013800138000999")
        self.assertNotIn("[手机号]", out)

    def test_multiple_phones(self):
        out, stats = filter_message("我 13800138000 他 13900139000")
        self.assertEqual(stats.get("phone"), 2)
        self.assertEqual(out.count("[手机号]"), 2)


class TestIdCardPattern(unittest.TestCase):
    """身份证号：18 位，最后一位可为 X"""

    def test_valid_18_digit(self):
        # 110101 19900101 1234
        out, stats = filter_message("身份证 110101199001011234 谢谢")
        self.assertIn("[身份证]", out)
        self.assertEqual(stats.get("id_card"), 1)

    def test_with_x_suffix(self):
        out, stats = filter_message("证件号 11010119900101123X")
        self.assertIn("[身份证]", out)
        self.assertEqual(stats.get("id_card"), 1)

    def test_with_lowercase_x(self):
        out, _ = filter_message("证件号 11010119900101123x")
        self.assertIn("[身份证]", out)

    def test_invalid_month_not_matched(self):
        # 月份 13 非法
        out, _ = filter_message("数字 110101199013011234")
        self.assertNotIn("[身份证]", out)

    def test_invalid_day_not_matched(self):
        # 日 32 非法
        out, _ = filter_message("数字 110101199001321234")
        self.assertNotIn("[身份证]", out)


class TestBankCardPattern(unittest.TestCase):
    """银行卡号：16-19 位"""

    def test_16_digit_card(self):
        out, stats = filter_message("卡号 6222021234567890")
        self.assertIn("[银行卡]", out)
        self.assertEqual(stats.get("bank_card"), 1)

    def test_with_spaces(self):
        out, stats = filter_message("卡号 6222 0212 3456 7890")
        self.assertIn("[银行卡]", out)
        self.assertEqual(stats.get("bank_card"), 1)

    def test_19_digit_card(self):
        out, stats = filter_message("卡号 6222021234567890123")
        self.assertIn("[银行卡]", out)


class TestEmailPattern(unittest.TestCase):

    def test_simple_email(self):
        out, stats = filter_message("发到 user@example.com 即可")
        self.assertIn("[邮箱]", out)
        self.assertEqual(stats.get("email"), 1)

    def test_email_with_dots_and_pluses(self):
        out, stats = filter_message("地址：first.last+tag@sub.example.co")
        self.assertIn("[邮箱]", out)
        self.assertEqual(stats.get("email"), 1)

    def test_no_at_no_match(self):
        out, _ = filter_message("just a sentence with no email")
        self.assertNotIn("[邮箱]", out)


class TestAddressPattern(unittest.TestCase):

    def test_full_address(self):
        out, stats = filter_message("我家在北京市朝阳区建国路88号SOHO现代城1号楼2002室")
        self.assertIn("[地址]", out)
        self.assertEqual(stats.get("address"), 1)

    def test_address_in_sentence(self):
        out, _ = filter_message("快递发上海市浦东新区世纪大道100号10楼吧")
        self.assertIn("[地址]", out)

    def test_partial_keywords_only_no_match(self):
        # 只有"市"没有路号楼室不应匹配
        out, _ = filter_message("我去市里了")
        self.assertNotIn("[地址]", out)


class TestBlockedWords(unittest.TestCase):

    def test_blocked_word_replaced(self):
        out, stats = filter_message("公司机密项目 Aurora 进展", blocked_words=["Aurora"])
        self.assertIn("[已屏蔽]", out)
        self.assertNotIn("Aurora", out)
        self.assertEqual(stats.get("blocked_word"), 1)

    def test_multiple_blocked_words_count(self):
        out, stats = filter_message("Aurora 和 Aurora 都要保密", blocked_words=["Aurora"])
        self.assertEqual(out.count("[已屏蔽]"), 2)
        self.assertEqual(stats.get("blocked_word"), 2)

    def test_no_blocked_word_no_change(self):
        original = "今天天气不错"
        out, stats = filter_message(original, blocked_words=["机密"])
        self.assertEqual(out, original)
        self.assertNotIn("blocked_word", stats)


class TestCleanMessage(unittest.TestCase):
    """无 PII 的普通文本应保持不变"""

    def test_chitchat_unchanged(self):
        original = "今晚吃啥？我有点饿了 哈哈"
        out, stats = filter_message(original)
        self.assertEqual(out, original)
        self.assertEqual(stats, {})

    def test_emoji_and_punctuation_unchanged(self):
        original = "好叭~ 那就这样吧😄"
        out, stats = filter_message(original)
        self.assertEqual(out, original)


class TestFilterMessagesBatch(unittest.TestCase):

    def test_batch_aggregates_stats(self):
        messages = [
            {"role": "me", "content": "电话 13800138000"},
            {"role": "other", "content": "邮箱 a@b.com"},
            {"role": "me", "content": "今天天气不错"},
        ]
        filtered, summary = filter_messages(messages)

        self.assertEqual(summary["total_messages"], 3)
        self.assertEqual(summary["filtered_messages"], 2)
        self.assertEqual(summary["details"].get("phone"), 1)
        self.assertEqual(summary["details"].get("email"), 1)

    def test_preserves_other_fields(self):
        messages = [{"role": "me", "content": "x", "timestamp": 12345}]
        filtered, _ = filter_messages(messages)
        self.assertEqual(filtered[0]["timestamp"], 12345)
        self.assertEqual(filtered[0]["role"], "me")

    def test_empty_list(self):
        filtered, summary = filter_messages([])
        self.assertEqual(filtered, [])
        self.assertEqual(summary["total_messages"], 0)
        self.assertEqual(summary["filtered_messages"], 0)


class TestLoadBlockedWords(unittest.TestCase):

    def test_load_strips_and_skips_comments(self):
        with tempfile.NamedTemporaryFile(
            "w", suffix=".txt", delete=False, encoding="utf-8"
        ) as f:
            f.write("# 这是注释\n")
            f.write("机密项目\n")
            f.write("\n")
            f.write("  内部代号  \n")
            tmp_path = Path(f.name)

        try:
            words = load_blocked_words(tmp_path)
            self.assertIn("机密项目", words)
            self.assertIn("内部代号", words)
            self.assertEqual(len(words), 2)
        finally:
            tmp_path.unlink()

    def test_missing_file_returns_empty(self):
        words = load_blocked_words(Path("/nonexistent/path/blocked.txt"))
        self.assertEqual(words, [])


class TestCombinedPII(unittest.TestCase):
    """同一条消息混合多种 PII 都要被过滤"""

    def test_phone_and_email_in_one_message(self):
        out, stats = filter_message("电话 13800138000 邮箱 a@b.com")
        self.assertIn("[手机号]", out)
        self.assertIn("[邮箱]", out)
        self.assertEqual(stats.get("phone"), 1)
        self.assertEqual(stats.get("email"), 1)


if __name__ == "__main__":
    unittest.main()
