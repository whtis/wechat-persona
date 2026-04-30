#!/usr/bin/env python3
"""
analyze_style 单元测试

风格统计是项目的核心引擎，最终生成 persona 的"具体行为"全部依赖这里的
中文分词、emoji 提取、消息分布、口头禅打分等逻辑。这些用例锁定关键的
统计语义，避免后续修改时悄悄改变 persona 结果。

运行：python -m unittest tests.test_analyze_style
"""

import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from tools.analyze_style import (
    _extract_json,
    extract_emoji,
    generate_style_report,
    select_typical_conversations,
    statistical_analysis,
    tokenize_chinese,
)


def make_msg(is_sender: int, content: str, timestamp: int) -> dict:
    """构造一条测试消息"""
    return {"is_sender": is_sender, "content": content, "timestamp": timestamp}


class TestTokenizeChinese(unittest.TestCase):
    """中文分词：按标点/空格切段，中文段做 bigram + trigram，英文整词保留"""

    def test_empty_string(self):
        self.assertEqual(tokenize_chinese(""), [])

    def test_pure_punctuation(self):
        # 全部是标点，没有可提取的中英文/数字段落
        self.assertEqual(tokenize_chinese("，。！？"), [])

    def test_short_chinese_kept_whole(self):
        # ≤4 字的中文段不切分
        self.assertEqual(tokenize_chinese("你好"), ["你好"])
        self.assertEqual(tokenize_chinese("今天天气"), ["今天天气"])

    def test_long_chinese_emits_bigram_and_trigram(self):
        # "我今天去公司" 长度 6 → bigram(5) + trigram(4) = 9 个 token
        tokens = tokenize_chinese("我今天去公司")
        self.assertIn("我今", tokens)
        self.assertIn("今天", tokens)
        self.assertIn("去公司", tokens)
        self.assertEqual(len(tokens), 9)

    def test_english_lowercased_and_kept_whole(self):
        tokens = tokenize_chinese("Hello World")
        self.assertEqual(tokens, ["hello", "world"])

    def test_numbers_extracted_separately(self):
        tokens = tokenize_chinese("买了 3 个")
        self.assertIn("买了", tokens)
        self.assertIn("3", tokens)
        # 数字与中文段不会合并
        self.assertNotIn("3个", tokens)

    def test_mixed_chinese_english_split(self):
        # 中英文应被切到不同段；≤4 字的中文段保留整段不切 bigram
        tokens = tokenize_chinese("我用Python写代码")
        self.assertIn("python", tokens)
        self.assertIn("我用", tokens)
        self.assertIn("写代码", tokens)


class TestExtractEmoji(unittest.TestCase):
    """emoji 提取：Unicode emoji + 方括号表情 [微笑]"""

    def test_plain_text_no_emoji(self):
        self.assertEqual(extract_emoji("今天天气真好"), [])

    def test_single_unicode_emoji(self):
        emojis = extract_emoji("今天😄真开心")
        self.assertEqual(emojis, ["😄"])

    def test_consecutive_emojis_grouped(self):
        # 正则用 +，连续 emoji 会被合并成一个匹配段
        emojis = extract_emoji("好耶😄😄😄")
        self.assertEqual(emojis, ["😄😄😄"])

    def test_bracket_emoji(self):
        emojis = extract_emoji("好的[微笑]")
        self.assertEqual(emojis, ["[微笑]"])

    def test_multiple_bracket_emojis(self):
        emojis = extract_emoji("[微笑][捂脸]晚安")
        self.assertIn("[微笑]", emojis)
        self.assertIn("[捂脸]", emojis)

    def test_mixed_unicode_and_bracket(self):
        emojis = extract_emoji("收到[OK]🎉")
        self.assertIn("[OK]", emojis)
        self.assertIn("🎉", emojis)


class TestExtractJson(unittest.TestCase):
    """LLM 回复 JSON 提取：处理 ```json 围栏 / 裸 JSON / 解析失败的 fallback"""

    def test_fenced_json_block(self):
        text = '前言\n```json\n{"name": "alice", "age": 3}\n```\n后记'
        self.assertEqual(_extract_json(text), {"name": "alice", "age": 3})

    def test_plain_fence_without_lang_tag(self):
        text = '```\n{"ok": true}\n```'
        self.assertEqual(_extract_json(text), {"ok": True})

    def test_bare_json(self):
        self.assertEqual(_extract_json('{"x": 1}'), {"x": 1})

    def test_invalid_json_returns_raw_fallback(self):
        # 既不是 fenced 也不是合法 JSON → 走 raw_analysis 兜底
        result = _extract_json("这就是一段普通分析文本")
        self.assertEqual(result, {"raw_analysis": "这就是一段普通分析文本"})

    def test_fenced_invalid_falls_through_to_bare(self):
        # ``` 围栏里是坏 JSON,但围栏外有合法 JSON ——
        # 当前实现会先尝试围栏（失败），再 json.loads 整段（也失败），最终走 raw_analysis
        text = '```json\n{not valid}\n```'
        result = _extract_json(text)
        self.assertIn("raw_analysis", result)


class TestStatisticalAnalysisBasics(unittest.TestCase):
    """statistical_analysis：核心统计函数的形状与计数"""

    def test_no_their_messages_returns_empty(self):
        # 全是"我"的消息 → 没有对方语料，无法分析
        messages = [make_msg(1, "你好", 1000), make_msg(1, "在吗", 2000)]
        with redirect_stdout(io.StringIO()):
            style = statistical_analysis(messages)
        self.assertEqual(style, {})

    def test_empty_messages_returns_empty(self):
        with redirect_stdout(io.StringIO()):
            style = statistical_analysis([])
        self.assertEqual(style, {})

    def test_msg_counts(self):
        messages = [
            make_msg(0, "嗯嗯", 1000),
            make_msg(1, "好的", 1100),
            make_msg(0, "明天见", 1200),
        ]
        with redirect_stdout(io.StringIO()):
            style = statistical_analysis(messages)
        self.assertEqual(style["msg_count"]["total"], 3)
        self.assertEqual(style["msg_count"]["theirs"], 2)
        self.assertEqual(style["msg_count"]["mine"], 1)

    def test_avg_msg_length_uses_their_messages_only(self):
        # 对方消息：长度 2 + 长度 4 = 平均 3
        messages = [
            make_msg(0, "你好", 1000),         # len 2
            make_msg(1, "我超长的回复啊啊啊", 1100),  # 不计入
            make_msg(0, "今天天气", 1200),     # len 4
        ]
        with redirect_stdout(io.StringIO()):
            style = statistical_analysis(messages)
        self.assertEqual(style["avg_msg_length"], 3.0)


class TestStatisticalAnalysisLengthDistribution(unittest.TestCase):
    """消息长度分布：≤5 / 6-20 / 21-50 / >50"""

    def test_length_buckets_sum_to_one(self):
        messages = [
            make_msg(0, "嗯", 1000),                     # short
            make_msg(0, "今天天气真不错呢", 1100),         # medium (8字)
            make_msg(0, "今" * 30, 1200),                # long (30字)
            make_msg(0, "今" * 100, 1300),               # very_long
        ]
        with redirect_stdout(io.StringIO()):
            style = statistical_analysis(messages)
        dist = style["msg_length_distribution"]
        self.assertAlmostEqual(dist["short_le5"], 0.25)
        self.assertAlmostEqual(dist["medium_6to20"], 0.25)
        self.assertAlmostEqual(dist["long_21to50"], 0.25)
        self.assertAlmostEqual(dist["very_long_gt50"], 0.25)

    def test_boundary_5_chars_is_short(self):
        # 5 字应归入 short（≤5）
        messages = [make_msg(0, "12345", 1000)]
        with redirect_stdout(io.StringIO()):
            style = statistical_analysis(messages)
        self.assertEqual(style["msg_length_distribution"]["short_le5"], 1.0)


class TestStatisticalAnalysisCatchphrases(unittest.TestCase):
    """口头禅：对方使用频率显著高于我（score = their / (mine + 1) ≥ 2）"""

    def test_word_used_only_by_them_is_catchphrase(self):
        # "好叭" 必须作为独立 token 出现 ≥3 次：≤4 字的中文段会整段保留为单 token，
        # 所以 "好叭好叭" 会被分成 ["好叭好叭"]，不会贡献到 "好叭" 的计数。
        messages = [
            make_msg(0, "好叭", 1000),
            make_msg(0, "好叭", 1100),
            make_msg(0, "好叭", 1200),
            make_msg(0, "好叭", 1300),
            make_msg(1, "嗯", 1400),
        ]
        with redirect_stdout(io.StringIO()):
            style = statistical_analysis(messages)
        cp_words = {cp["word"] for cp in style["catchphrases"]}
        self.assertIn("好叭", cp_words)

    def test_word_used_equally_by_both_not_catchphrase(self):
        # 双方各用 3 次 → score = 3/4 < 2 → 不算口头禅
        messages = [
            make_msg(0, "好的", 1000), make_msg(0, "好的", 1100), make_msg(0, "好的", 1200),
            make_msg(1, "好的", 1300), make_msg(1, "好的", 1400), make_msg(1, "好的", 1500),
        ]
        with redirect_stdout(io.StringIO()):
            style = statistical_analysis(messages)
        cp_words = {cp["word"] for cp in style["catchphrases"]}
        self.assertNotIn("好的", cp_words)


class TestStatisticalAnalysisEmojis(unittest.TestCase):

    def test_top_emojis_counts_their_only(self):
        messages = [
            make_msg(0, "晚安🌙", 1000),
            make_msg(0, "🌙🌙", 1100),
            make_msg(1, "🎉", 1200),  # 我用的不计入
        ]
        with redirect_stdout(io.StringIO()):
            style = statistical_analysis(messages)
        emoji_map = {e["emoji"]: e["count"] for e in style["top_emojis"]}
        # 🌙 出现在两条对方消息里：第一条 1 次，第二条作为 "🌙🌙" 整段算 1 次匹配
        self.assertIn("🌙", emoji_map)
        self.assertNotIn("🎉", emoji_map)


class TestStatisticalAnalysisPunctuation(unittest.TestCase):

    def test_exclamation_question_ratios(self):
        messages = [
            make_msg(0, "好啊！", 1000),
            make_msg(0, "真的吗？", 1100),
            make_msg(0, "嗯嗯", 1200),
            make_msg(0, "对！", 1300),
        ]
        with redirect_stdout(io.StringIO()):
            style = statistical_analysis(messages)
        ph = style["punctuation_habits"]
        # 4 条对方消息：2 条带感叹号，1 条带问号，1 条无任何句末标点
        self.assertAlmostEqual(ph["exclamation_ratio"], 0.5)
        self.assertAlmostEqual(ph["question_ratio"], 0.25)
        self.assertAlmostEqual(ph["no_punctuation_ratio"], 0.25)


class TestStatisticalAnalysisReplyPattern(unittest.TestCase):
    """连发检测：对方连续 3 条消息（间隔<30s）算一次 burst"""

    def test_short_burst_pattern(self):
        # 3 条对方消息间隔很短 → 一次 burst；没有非 burst → short_burst
        messages = [
            make_msg(0, "在吗", 1000),
            make_msg(0, "我想问你个事", 1010),
            make_msg(0, "你忙不忙", 1020),
        ]
        with redirect_stdout(io.StringIO()):
            style = statistical_analysis(messages)
        self.assertEqual(style["reply_pattern"], "short_burst")

    def test_single_message_pattern(self):
        # 间隔很大，全是单条 → single_message
        messages = [
            make_msg(0, "在吗", 1000),
            make_msg(0, "在不在", 5000),
            make_msg(0, "回我啊", 9000),
        ]
        with redirect_stdout(io.StringIO()):
            style = statistical_analysis(messages)
        self.assertEqual(style["reply_pattern"], "single_message")


class TestStatisticalAnalysisResponseSpeed(unittest.TestCase):
    """response_speed: 中位数 <60 very_fast / <300 fast / <900 normal / 否则 slow"""

    def _run(self, gaps):
        # 根据指定的 [我→对方] 间隔列表构造消息
        messages = []
        t = 1000
        for gap in gaps:
            messages.append(make_msg(1, "我说话", t))
            t += gap
            messages.append(make_msg(0, "他回复", t))
            t += 100
        with redirect_stdout(io.StringIO()):
            return statistical_analysis(messages)

    def test_very_fast(self):
        style = self._run([10, 20, 30])
        self.assertEqual(style["response_speed"], "very_fast")

    def test_fast(self):
        style = self._run([100, 150, 200])
        self.assertEqual(style["response_speed"], "fast")

    def test_normal(self):
        style = self._run([400, 500, 600])
        self.assertEqual(style["response_speed"], "normal")

    def test_unknown_when_no_my_to_their_pair(self):
        # 全是对方消息，没有 [我→对方] 对 → unknown
        messages = [make_msg(0, "你好", 1000), make_msg(0, "在吗", 2000)]
        with redirect_stdout(io.StringIO()):
            style = statistical_analysis(messages)
        self.assertEqual(style["response_speed"], "unknown")


class TestSelectTypicalConversations(unittest.TestCase):
    """精选典型对话：5 分钟无消息分割，得分排序，同日上限"""

    def test_empty_messages(self):
        self.assertEqual(select_typical_conversations([], {}), [])

    def test_5min_gap_splits_conversations(self):
        # 两段对话间隔 > 300s，应被切成 2 段
        messages = [
            make_msg(1, "嗨", 1000),
            make_msg(0, "嗨嗨", 1010),
            make_msg(1, "在干嘛", 5000),     # 距上一条 3990s，新片段
            make_msg(0, "看剧", 5010),
        ]
        examples = select_typical_conversations(messages, {"avg_msg_length": 3})
        # 2 段都包含双方对话，应被选出
        self.assertEqual(len(examples), 2)

    def test_skips_conversations_without_their_message(self):
        # 一段全是"我说话"，无对方语料 → 不会被选入
        messages = [make_msg(1, "我自言自语", 1000), make_msg(1, "在吗", 1100)]
        examples = select_typical_conversations(messages, {"avg_msg_length": 3})
        self.assertEqual(examples, [])

    def test_top_n_limit(self):
        # 构造 10 段独立对话（每段间隔 > 300s），top_n=3 应只返回 3 段
        messages = []
        t = 1000
        for _ in range(10):
            messages.append(make_msg(1, "嗨", t))
            messages.append(make_msg(0, "嗨", t + 10))
            t += 1000
        examples = select_typical_conversations(messages, {"avg_msg_length": 2}, top_n=3)
        self.assertEqual(len(examples), 3)


class TestGenerateStyleReport(unittest.TestCase):
    """report 生成：仅做形状检查，确保关键章节都被渲染"""

    def _sample_style(self):
        return {
            "msg_count": {"total": 100, "theirs": 60, "mine": 40},
            "avg_msg_length": 8.5,
            "msg_length_distribution": {
                "short_le5": 0.3, "medium_6to20": 0.5,
                "long_21to50": 0.15, "very_long_gt50": 0.05,
            },
            "top_words": [{"word": "今天", "count": 12}],
            "catchphrases": [{"word": "好叭", "count": 8, "score": 4.0}],
            "top_emojis": [{"emoji": "🌙", "count": 5}],
            "punctuation_habits": {
                "exclamation_ratio": 0.2, "ellipsis_ratio": 0.1,
                "question_ratio": 0.15, "no_punctuation_ratio": 0.4,
            },
            "top_tone_words": [{"word": "哈哈", "count": 20}],
            "reply_pattern": "short_burst",
            "active_hours": [22, 23, 0],
            "response_speed": "fast",
            "avg_response_seconds": 120.0,
            "median_response_seconds": 90.0,
            "initiator_ratio": 0.45,
        }

    def test_report_contains_core_sections_without_llm(self):
        report = generate_style_report(self._sample_style())
        for section in ("基础统计", "消息长度分布", "口头禅", "高频词", "常用表情",
                        "常用语气词", "标点习惯", "活跃时段"):
            self.assertIn(section, report, f"缺少章节: {section}")
        # 不应包含 LLM 章节
        self.assertNotIn("LLM 风格分析", report)

    def test_report_includes_llm_raw_analysis_fallback(self):
        report = generate_style_report(
            self._sample_style(),
            llm_result={"raw_analysis": "这是模型的原始分析"},
        )
        self.assertIn("LLM 风格分析", report)
        self.assertIn("这是模型的原始分析", report)

    def test_report_includes_structured_llm_result(self):
        report = generate_style_report(
            self._sample_style(),
            llm_result={
                "overall_summary": "话不多但有梗",
                "unique_behaviors": [{"behavior": "爱用'好叭'", "evidence": "好叭好叭"}],
                "situational_responses": {"good_news": "会发好多感叹号"},
            },
        )
        self.assertIn("话不多但有梗", report)
        self.assertIn("爱用'好叭'", report)
        self.assertIn("好消息", report)


if __name__ == "__main__":
    unittest.main()
