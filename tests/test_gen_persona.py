#!/usr/bin/env python3
"""
gen_persona 单元测试

gen_persona 是项目最终输出的"组装车间"：把 analyze_style 的统计结果填进
五层 persona 模板，再合成 SKILL.md，并维护 contacts/{slug}/ 下的版本。
这些测试锁定模板模式的关键产出（Layer 0 的具体行为规则、各 Layer 的
内容来源），以及纠正/重新生成时的版本递增与文件回写。

运行：python -m unittest tests.test_gen_persona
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

from tools import gen_persona
from tools.gen_persona import (
    _find_slug,
    apply_correction,
    format_few_shot_examples,
    generate_persona_from_template,
    slugify,
    synthesize_skill,
)


def make_style(**overrides) -> dict:
    """构造一个最小可用的 style 字典，测试时按需覆盖字段"""
    base = {
        "avg_msg_length": 8,
        "reply_pattern": "single",
        "catchphrases": [],
        "top_emojis": [],
        "top_tone_words": [],
        "punctuation_habits": {
            "no_punctuation_ratio": 0.0,
            "exclamation_ratio": 0.0,
            "ellipsis_ratio": 0.0,
            "question_ratio": 0.0,
        },
        "response_speed": "normal",
        "initiator_ratio": 0.5,
        "msg_length_distribution": {
            "short_le5": 0.2,
            "medium_6to20": 0.5,
            "long_21to50": 0.2,
            "very_long_gt50": 0.1,
        },
        "active_hours": [],
    }
    base.update(overrides)
    return base


class TestSlugify(unittest.TestCase):
    """slugify：决定联系人在文件系统的目录名，必须可逆且不丢中文"""

    def test_empty_returns_unknown(self):
        self.assertEqual(slugify(""), "unknown")

    def test_only_special_chars_returns_unknown(self):
        # 全是被替换为 _ 的字符 → strip 后空 → 兜底 unknown
        self.assertEqual(slugify("!!!"), "unknown")

    def test_preserves_chinese(self):
        self.assertEqual(slugify("张三"), "张三")

    def test_preserves_ascii_letters_and_digits(self):
        self.assertEqual(slugify("alice42"), "alice42")

    def test_preserves_hyphen(self):
        # 正则白名单包含 - ，应原样保留
        self.assertEqual(slugify("alice-bob"), "alice-bob")

    def test_replaces_space_with_underscore(self):
        self.assertEqual(slugify("张 三"), "张_三")

    def test_replaces_punctuation_with_underscore(self):
        self.assertEqual(slugify("a.b@c"), "a_b_c")

    def test_strips_leading_trailing_underscore(self):
        # 头尾的特殊字符替换后产生 _，应被 strip 掉
        self.assertEqual(slugify("!alice!"), "alice")


class TestFormatFewShotExamples(unittest.TestCase):
    """few-shot 渲染：'我' → 用户标签，其它角色 → 联系人名称"""

    def _example(self, date: str, dialogue: list) -> dict:
        return {"date": date, "dialogue": dialogue}

    def test_empty_returns_empty_string(self):
        self.assertEqual(format_few_shot_examples([], "张三"), "")

    def test_my_role_renders_as_user(self):
        out = format_few_shot_examples(
            [self._example("2026-01-01", [{"role": "我", "content": "嗨"}])],
            "张三",
        )
        self.assertIn("**用户**: 嗨", out)

    def test_their_role_renders_as_contact_name(self):
        out = format_few_shot_examples(
            [self._example("2026-01-01", [{"role": "对方", "content": "嗨嗨"}])],
            "张三",
        )
        self.assertIn("**张三**: 嗨嗨", out)

    def test_includes_date_in_italics(self):
        out = format_few_shot_examples(
            [self._example("2026-01-01", [{"role": "我", "content": "x"}])],
            "张三",
        )
        self.assertIn("*2026-01-01*", out)

    def test_caps_at_30_examples(self):
        many = [
            self._example(f"2026-01-{i:02d}", [{"role": "我", "content": "x"}])
            for i in range(1, 41)
        ]
        out = format_few_shot_examples(many, "张三")
        # 第 30 段应渲染，第 31 段不应渲染
        self.assertIn("### 对话 30", out)
        self.assertNotIn("### 对话 31", out)


class TestGeneratePersonaFromTemplateLayer0(unittest.TestCase):
    """Layer 0 核心行为规则：persona 中"具体行为"的主要来源，必须随统计数据变化"""

    def test_short_burst_uses_burst_phrasing(self):
        out = generate_persona_from_template(
            make_style(reply_pattern="short_burst", avg_msg_length=4),
            [],
            {"name": "张三", "relationship": "朋友"},
        )
        self.assertIn("拆成好几条", out)
        # 平均长度被嵌入文案
        self.assertIn("4", out)

    def test_single_message_pattern_uses_single_phrasing(self):
        out = generate_persona_from_template(
            make_style(reply_pattern="single", avg_msg_length=20),
            [],
            {"name": "张三", "relationship": "朋友"},
        )
        self.assertIn("一条消息说完", out)

    def test_top_5_catchphrases_in_layer0(self):
        catchphrases = [{"word": f"词{i}", "count": 10 - i} for i in range(7)]
        out = generate_persona_from_template(
            make_style(catchphrases=catchphrases),
            [],
            {"name": "张三", "relationship": "朋友"},
        )
        # Layer 0 取 top 5
        layer0 = out.split("## Layer 1")[0]
        for i in range(5):
            self.assertIn(f"「词{i}」", layer0)
        # 第 6、7 个不应出现在 Layer 0 行为列表
        self.assertNotIn("「词5」", layer0)
        self.assertNotIn("「词6」", layer0)

    def test_top_5_emojis_in_layer0(self):
        emojis = [{"emoji": e, "count": 10} for e in ["🌙", "✨", "🎉", "👀", "💯", "🔥"]]
        out = generate_persona_from_template(
            make_style(top_emojis=emojis),
            [],
            {"name": "张三", "relationship": "朋友"},
        )
        layer0 = out.split("## Layer 1")[0]
        for e in ["🌙", "✨", "🎉", "👀", "💯"]:
            self.assertIn(e, layer0)
        self.assertNotIn("🔥", layer0)

    def test_tone_words_listed_in_layer0(self):
        out = generate_persona_from_template(
            make_style(top_tone_words=[{"word": "哈哈", "count": 30}]),
            [],
            {"name": "张三", "relationship": "朋友"},
        )
        self.assertIn("「哈哈」", out)

    def test_high_no_punctuation_ratio_emits_rule(self):
        out = generate_persona_from_template(
            make_style(punctuation_habits={
                "no_punctuation_ratio": 0.7,
                "exclamation_ratio": 0.0,
                "ellipsis_ratio": 0.0,
                "question_ratio": 0.0,
            }),
            [],
            {"name": "张三", "relationship": "朋友"},
        )
        self.assertIn("不加标点", out)

    def test_high_exclamation_ratio_emits_rule(self):
        # no_punctuation < 0.5，exclamation > 0.2 → 进入感叹号分支
        out = generate_persona_from_template(
            make_style(punctuation_habits={
                "no_punctuation_ratio": 0.1,
                "exclamation_ratio": 0.3,
                "ellipsis_ratio": 0.0,
                "question_ratio": 0.0,
            }),
            [],
            {"name": "张三", "relationship": "朋友"},
        )
        layer0 = out.split("## Layer 1")[0]
        self.assertIn("感叹号", layer0)

    def test_high_ellipsis_ratio_emits_rule(self):
        # 走到 ellipsis 分支需要 exclamation <= 0.2 且 ellipsis > 0.15
        out = generate_persona_from_template(
            make_style(punctuation_habits={
                "no_punctuation_ratio": 0.1,
                "exclamation_ratio": 0.0,
                "ellipsis_ratio": 0.2,
                "question_ratio": 0.0,
            }),
            [],
            {"name": "张三", "relationship": "朋友"},
        )
        layer0 = out.split("## Layer 1")[0]
        self.assertIn("省略号", layer0)

    def test_very_fast_response_speed_emits_rule(self):
        out = generate_persona_from_template(
            make_style(response_speed="very_fast"),
            [],
            {"name": "张三", "relationship": "朋友"},
        )
        self.assertIn("秒回", out)

    def test_slow_response_speed_emits_rule(self):
        out = generate_persona_from_template(
            make_style(response_speed="slow"),
            [],
            {"name": "张三", "relationship": "朋友"},
        )
        self.assertIn("回消息比较慢", out)

    def test_high_initiator_emits_rule(self):
        out = generate_persona_from_template(
            make_style(initiator_ratio=0.8),
            [],
            {"name": "张三", "relationship": "朋友"},
        )
        layer0 = out.split("## Layer 1")[0]
        self.assertIn("主动", layer0)

    def test_low_initiator_emits_rule(self):
        out = generate_persona_from_template(
            make_style(initiator_ratio=0.2),
            [],
            {"name": "张三", "relationship": "朋友"},
        )
        layer0 = out.split("## Layer 1")[0]
        self.assertIn("被动", layer0)


class TestGeneratePersonaFromTemplateLayer1(unittest.TestCase):
    """Layer 1 身份背景：仅渲染填了的字段"""

    def test_name_and_relationship_always_rendered(self):
        out = generate_persona_from_template(
            make_style(),
            [],
            {"name": "张三", "relationship": "同事"},
        )
        self.assertIn("称呼: 张三", out)
        self.assertIn("和用户的关系: 同事", out)

    def test_optional_fields_skipped_when_empty(self):
        out = generate_persona_from_template(
            make_style(),
            [],
            {"name": "张三", "relationship": "朋友"},
        )
        self.assertNotIn("性别:", out)
        self.assertNotIn("年龄段:", out)
        self.assertNotIn("职业:", out)
        self.assertNotIn("一句话描述:", out)

    def test_optional_fields_rendered_when_present(self):
        out = generate_persona_from_template(
            make_style(),
            [],
            {
                "name": "张三",
                "relationship": "朋友",
                "gender": "男",
                "age_range": "30-40",
                "occupation": "工程师",
                "description": "话不多但好玩",
            },
        )
        self.assertIn("性别: 男", out)
        self.assertIn("年龄段: 30-40", out)
        self.assertIn("职业: 工程师", out)
        self.assertIn("一句话描述: 话不多但好玩", out)


class TestGeneratePersonaFromTemplateLayer2(unittest.TestCase):
    """Layer 2 表达风格：列出 top10 口头禅 / top5 表情 / 真实回复样本"""

    def test_top_10_catchphrases_listed_in_layer2(self):
        catchphrases = [{"word": f"词{i}", "count": 20 - i} for i in range(12)]
        out = generate_persona_from_template(
            make_style(catchphrases=catchphrases),
            [],
            {"name": "张三", "relationship": "朋友"},
        )
        layer2 = out.split("## Layer 2")[1].split("## Layer 3")[0]
        for i in range(10):
            self.assertIn(f"「词{i}」（出现 {20 - i} 次）", layer2)
        self.assertNotIn("「词10」", layer2)

    def test_short_le5_dominant_phrasing(self):
        out = generate_persona_from_template(
            make_style(msg_length_distribution={
                "short_le5": 0.6,
                "medium_6to20": 0.3,
                "long_21to50": 0.05,
                "very_long_gt50": 0.05,
            }),
            [],
            {"name": "张三", "relationship": "朋友"},
        )
        self.assertIn("超短消息", out)

    def test_very_long_gt50_dominant_phrasing(self):
        out = generate_persona_from_template(
            make_style(msg_length_distribution={
                "short_le5": 0.1,
                "medium_6to20": 0.3,
                "long_21to50": 0.3,
                "very_long_gt50": 0.3,
            }),
            [],
            {"name": "张三", "relationship": "朋友"},
        )
        self.assertIn("长消息", out)

    def test_extracts_their_first_message_per_example(self):
        # 应只取每段对话中"对方"的第一条消息作为样本
        examples = [
            {"date": "2026-01-01", "dialogue": [
                {"role": "我", "content": "嗨"},
                {"role": "对方", "content": "你好"},
                {"role": "对方", "content": "在干嘛"},  # 同段第二条不取
            ]},
            {"date": "2026-01-02", "dialogue": [
                {"role": "对方", "content": "晚安"},
            ]},
        ]
        out = generate_persona_from_template(
            make_style(),
            examples,
            {"name": "张三", "relationship": "朋友"},
        )
        layer2 = out.split("## Layer 2")[1].split("## Layer 3")[0]
        self.assertIn("「你好」", layer2)
        self.assertIn("「晚安」", layer2)
        self.assertNotIn("「在干嘛」", layer2)

    def test_long_reply_sample_truncated_at_60(self):
        long_msg = "啊" * 80
        examples = [{
            "date": "2026-01-01",
            "dialogue": [{"role": "对方", "content": long_msg}],
        }]
        out = generate_persona_from_template(
            make_style(),
            examples,
            {"name": "张三", "relationship": "朋友"},
        )
        # 截断后追加 "..."；原始 80 字消息不应原样出现
        self.assertNotIn(long_msg, out)
        self.assertIn("「" + "啊" * 60 + "...」", out)


class TestGeneratePersonaFromTemplateLayer3(unittest.TestCase):
    """Layer 3 对话模式：速度映射、活跃时段、消息拆分"""

    def test_speed_mapped_to_chinese_label(self):
        out = generate_persona_from_template(
            make_style(response_speed="fast"),
            [],
            {"name": "张三", "relationship": "朋友"},
        )
        self.assertIn("回复速度: 较快回复", out)

    def test_unknown_speed_renders_unknown(self):
        out = generate_persona_from_template(
            make_style(response_speed="bogus"),
            [],
            {"name": "张三", "relationship": "朋友"},
        )
        self.assertIn("回复速度: 未知", out)

    def test_active_hours_formatted(self):
        out = generate_persona_from_template(
            make_style(active_hours=[22, 23, 0]),
            [],
            {"name": "张三", "relationship": "朋友"},
        )
        self.assertIn("活跃时段: 22:00, 23:00, 0:00", out)

    def test_short_burst_renders_layer3_split_phrasing(self):
        out = generate_persona_from_template(
            make_style(reply_pattern="short_burst"),
            [],
            {"name": "张三", "relationship": "朋友"},
        )
        self.assertIn("习惯连发多条短消息", out)


class TestGeneratePersonaFromTemplateLayer4And5(unittest.TestCase):
    """Layer 4/5：关系/备注 + 纠正占位"""

    def test_relationship_in_layer4(self):
        out = generate_persona_from_template(
            make_style(),
            [],
            {"name": "张三", "relationship": "前同事"},
        )
        self.assertIn("和用户是前同事关系", out)

    def test_notes_rendered_when_present(self):
        out = generate_persona_from_template(
            make_style(),
            [],
            {"name": "张三", "relationship": "朋友", "notes": "他不喜欢被催"},
        )
        self.assertIn("特别备注: 他不喜欢被催", out)

    def test_layer5_has_correction_placeholder(self):
        out = generate_persona_from_template(
            make_style(),
            [],
            {"name": "张三", "relationship": "朋友"},
        )
        # apply_correction 依赖这段占位文本做替换，必须保持稳定
        self.assertIn("暂无纠正记录", out)
        self.assertIn("--correct", out)


class TestSynthesizeSkill(unittest.TestCase):
    """SKILL.md 合成：模板占位符全部被填充"""

    def _contact_info(self) -> dict:
        return {
            "msg_count": 1234,
            "first_msg_date": "2024-01-01",
            "last_msg_date": "2026-01-01",
        }

    def test_contact_name_substituted_everywhere(self):
        skill = synthesize_skill("张三", "PERSONA_BODY", [], self._contact_info())
        # 模板里有多处 {contact_name}，不应残留
        self.assertNotIn("{contact_name}", skill)
        self.assertIn("张三", skill)

    def test_persona_content_embedded(self):
        skill = synthesize_skill("张三", "PERSONA_BODY", [], self._contact_info())
        self.assertIn("PERSONA_BODY", skill)
        self.assertNotIn("{persona_content}", skill)

    def test_few_shot_examples_embedded(self):
        examples = [{
            "date": "2026-01-01",
            "dialogue": [{"role": "对方", "content": "测试样本"}],
        }]
        skill = synthesize_skill("张三", "PERSONA_BODY", examples, self._contact_info())
        self.assertIn("测试样本", skill)
        self.assertNotIn("{few_shot_examples}", skill)

    def test_metadata_substituted(self):
        skill = synthesize_skill("张三", "PERSONA_BODY", [], self._contact_info(), version="2.5")
        self.assertIn("1234", skill)
        self.assertIn("2024-01-01 ~ 2026-01-01", skill)
        self.assertIn("2.5", skill)
        self.assertNotIn("{msg_count}", skill)
        self.assertNotIn("{date_range}", skill)
        self.assertNotIn("{generated_at}", skill)
        self.assertNotIn("{version}", skill)

    def test_default_version_is_1_0(self):
        skill = synthesize_skill("张三", "PERSONA_BODY", [], self._contact_info())
        self.assertIn("版本：1.0", skill)


class _ContactsDirTestCase(unittest.TestCase):
    """共享：在 tmp 目录里搭一个临时的 contacts/，并 patch 模块常量"""

    def setUp(self):
        self.tmpdir = Path(tempfile.mkdtemp(prefix="genpersona_test_"))
        self.contacts_dir = self.tmpdir / "contacts"
        self.contacts_dir.mkdir()
        # 替换模块级常量，让被测函数读写 tmp 目录
        self._patcher = mock.patch.object(gen_persona, "CONTACTS_DIR", self.contacts_dir)
        self._patcher.start()

    def tearDown(self):
        self._patcher.stop()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _make_contact(self, slug: str, contact_id: str, persona: str,
                       version: str = "1.0", display_name: str | None = None) -> Path:
        """在 tmp contacts 目录里造一个完整的联系人目录"""
        d = self.contacts_dir / slug
        d.mkdir()
        (d / "persona.md").write_text(persona, encoding="utf-8")
        (d / "examples.json").write_text(
            json.dumps([{
                "date": "2026-01-01",
                "dialogue": [{"role": "对方", "content": "嗨"}],
            }], ensure_ascii=False),
            encoding="utf-8",
        )
        meta = {
            "contact_id": contact_id,
            "display_name": display_name or slug,
            "slug": slug,
            "version": version,
        }
        (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        # 占位 SKILL.md，apply_correction 会触发重新生成
        (d / "SKILL.md").write_text("OLD_SKILL", encoding="utf-8")
        return d


class TestFindSlug(_ContactsDirTestCase):
    """slug 查找：直接命名匹配 + meta.json contact_id 反查"""

    def test_returns_none_when_contacts_dir_missing(self):
        shutil.rmtree(self.contacts_dir)
        self.assertIsNone(_find_slug("anyone"))

    def test_direct_slug_match(self):
        self._make_contact("张三", "wx_zhangsan", persona="x")
        self.assertEqual(_find_slug("张三"), "张三")

    def test_match_via_meta_contact_id(self):
        # contact_id 与 slug 不同，应通过遍历 meta.json 找到
        self._make_contact("zhang_san", "wxid_abc123", persona="x")
        self.assertEqual(_find_slug("wxid_abc123"), "zhang_san")

    def test_returns_none_when_no_match(self):
        self._make_contact("alice", "wxid_alice", persona="x")
        self.assertIsNone(_find_slug("wxid_unknown"))


class TestApplyCorrection(_ContactsDirTestCase):
    """纠正机制：替换占位符 / 在末尾追加 / 触发 SKILL.md 版本递增"""

    _PERSONA_WITH_PLACEHOLDER = (
        "## Layer 5: 边界与纠正\n\n"
        "（暂无纠正记录。用户可通过 --correct 追加，例如：\"他不会这样说，他会说...\"）\n"
    )

    _PERSONA_WITHOUT_PLACEHOLDER = (
        "## Layer 5: 边界与纠正\n\n"
        "- [2026-01-01 12:00] 已有一条历史纠正\n"
    )

    def _silent_apply(self, contact_id: str, correction: str) -> None:
        """apply_correction 会 print 进度，测试里把 stdout 吞掉以保持输出干净"""
        with redirect_stdout(io.StringIO()):
            apply_correction(contact_id, correction)

    def test_replaces_placeholder(self):
        d = self._make_contact("alice", "wxid_alice",
                               persona=self._PERSONA_WITH_PLACEHOLDER)
        self._silent_apply("wxid_alice", "他不会说亲，他会说宝")
        persona = (d / "persona.md").read_text(encoding="utf-8")
        self.assertNotIn("暂无纠正记录", persona)
        self.assertIn("他不会说亲，他会说宝", persona)

    def test_appends_when_no_placeholder(self):
        d = self._make_contact("alice", "wxid_alice",
                               persona=self._PERSONA_WITHOUT_PLACEHOLDER)
        self._silent_apply("wxid_alice", "新增一条纠正")
        persona = (d / "persona.md").read_text(encoding="utf-8")
        # 历史纠正保留 + 新纠正追加
        self.assertIn("已有一条历史纠正", persona)
        self.assertIn("新增一条纠正", persona)

    def test_correction_triggers_skill_regeneration(self):
        d = self._make_contact("alice", "wxid_alice",
                               persona=self._PERSONA_WITH_PLACEHOLDER,
                               display_name="alice")
        self._silent_apply("wxid_alice", "纠正示例")
        skill = (d / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotEqual(skill, "OLD_SKILL")
        # 重新合成的 SKILL 必然包含联系人名和模板里的"AI 分身"标题
        self.assertIn("alice", skill)
        self.assertIn("AI 分身", skill)

    def test_correction_increments_version(self):
        d = self._make_contact("alice", "wxid_alice",
                               persona=self._PERSONA_WITH_PLACEHOLDER,
                               version="1.0")
        self._silent_apply("wxid_alice", "纠正示例")
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        # 1.0 → 1.1（最后一段 +1）
        self.assertEqual(meta["version"], "1.1")
        self.assertIn("updated_at", meta)

    def test_version_increment_handles_multipart(self):
        d = self._make_contact("alice", "wxid_alice",
                               persona=self._PERSONA_WITH_PLACEHOLDER,
                               version="2.3.7")
        self._silent_apply("wxid_alice", "x")
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["version"], "2.3.8")


if __name__ == "__main__":
    unittest.main()
