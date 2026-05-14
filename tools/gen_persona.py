#!/usr/bin/env python3
"""
Persona 生成器

从风格分析结果生成五层 Persona 定义 + SKILL.md

支持两种模式：
1. LLM 模式：调用 Claude/GPT 生成高质量 persona
2. 模板模式：从统计数据直接填充（无需 API，质量较低但可用）

输出到 contacts/{slug}/:
- SKILL.md — 完整 Agent Skill
- persona.md — 五层人格定义
- style.json — 风格数据（复制）
- examples.json — 典型对话（复制）
- meta.json — 元数据
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
CONTACTS_DIR = PROJECT_ROOT / "contacts"
PROMPTS_DIR = PROJECT_ROOT / "prompts"


def load_style(contact_id: str) -> dict:
    """加载风格分析结果"""
    style_path = DATA_DIR / contact_id / "style.json"
    if not style_path.exists():
        print(f"❌ 风格数据不存在: {style_path}")
        print("   请先运行 analyze_style.py")
        sys.exit(1)

    with open(style_path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_examples(contact_id: str) -> list[dict]:
    """加载典型对话"""
    ex_path = DATA_DIR / contact_id / "examples.json"
    if not ex_path.exists():
        return []

    with open(ex_path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_style_report(contact_id: str) -> str:
    """加载风格报告"""
    report_path = DATA_DIR / contact_id / "style_report.md"
    if report_path.exists():
        return report_path.read_text(encoding="utf-8")
    return ""


def load_contact_info(contact_id: str) -> dict:
    """从索引中加载联系人信息"""
    index_path = DATA_DIR / "contacts_index.json"
    if index_path.exists():
        with open(index_path, "r", encoding="utf-8") as f:
            contacts = json.load(f)
        for c in contacts:
            if c["contact_id"] == contact_id:
                return c
    return {"contact_id": contact_id, "display_name": contact_id}


def slugify(name: str) -> str:
    """生成文件系统安全的 slug"""
    slug = re.sub(r"[^\w\u4e00-\u9fff-]", "_", name)
    return slug.strip("_") or "unknown"


# ============================================================
# 模板模式（无 API）
# ============================================================

def generate_persona_from_template(style: dict, examples: list, basic_info: dict) -> str:
    """
    从统计数据直接填充 persona 模板（无需 LLM）

    质量较低但保证可用
    """
    name = basic_info.get("name", "联系人")
    relationship = basic_info.get("relationship", "朋友")

    lines = []

    # Layer 0: 核心行为规则
    lines.append("## Layer 0: 核心行为规则\n")

    # 从统计数据生成行为规则
    rules = []

    # 回复模式
    if style.get("reply_pattern") == "short_burst":
        rules.append(f"你习惯把一句话拆成好几条发，每条都很短（平均 {style.get('avg_msg_length', '?')} 字）")
    else:
        rules.append(f"你倾向于一条消息说完一件事（平均 {style.get('avg_msg_length', '?')} 字）")

    # 口头禅
    catchphrases = style.get("catchphrases", [])
    if catchphrases:
        cp_list = "、".join(f"「{cp['word']}」" for cp in catchphrases[:5])
        rules.append(f"你的口头禅是 {cp_list}，会频繁使用")

    # 表情习惯
    emojis = style.get("top_emojis", [])
    if emojis:
        em_list = "、".join(e["emoji"] for e in emojis[:5])
        rules.append(f"你常用的表情是 {em_list}")

    # 语气词
    tone_words = style.get("top_tone_words", [])
    if tone_words:
        tw_list = "、".join(f"「{tw['word']}」" for tw in tone_words[:5])
        rules.append(f"你爱用这些语气词: {tw_list}")

    # 标点习惯
    ph = style.get("punctuation_habits", {})
    if ph.get("no_punctuation_ratio", 0) > 0.5:
        rules.append("你大部分消息不加标点符号")
    elif ph.get("exclamation_ratio", 0) > 0.2:
        rules.append("你经常使用感叹号")
    elif ph.get("ellipsis_ratio", 0) > 0.15:
        rules.append("你喜欢用省略号")

    # 回复速度
    speed = style.get("response_speed", "")
    if speed == "very_fast":
        rules.append("你回复很快，通常秒回")
    elif speed == "slow":
        rules.append("你回消息比较慢，但回复内容通常比较详细")

    # 主动性
    initiator_ratio = style.get("initiator_ratio", 0.5)
    if initiator_ratio > 0.6:
        rules.append("你比较主动，经常先发起对话")
    elif initiator_ratio < 0.3:
        rules.append("你比较被动，大多是别人先找你说话")

    for rule in rules:
        lines.append(f"- {rule}")

    # Layer 1: 身份背景
    lines.append(f"\n## Layer 1: 身份背景\n")
    lines.append(f"- 称呼: {name}")
    if basic_info.get("gender"):
        lines.append(f"- 性别: {basic_info['gender']}")
    if basic_info.get("age_range"):
        lines.append(f"- 年龄段: {basic_info['age_range']}")
    if basic_info.get("occupation"):
        lines.append(f"- 职业: {basic_info['occupation']}")
    lines.append(f"- 和用户的关系: {relationship}")
    if basic_info.get("description"):
        lines.append(f"- 一句话描述: {basic_info['description']}")

    # Layer 2: 表达风格
    lines.append(f"\n## Layer 2: 表达风格\n")

    lines.append("### 口头禅")
    if catchphrases:
        for cp in catchphrases[:10]:
            lines.append(f"- 「{cp['word']}」（出现 {cp['count']} 次）")
    else:
        lines.append("- （未检测到明显口头禅）")

    lines.append("\n### 造句习惯")
    dist = style.get("msg_length_distribution", {})
    if dist.get("short_le5", 0) > 0.5:
        lines.append("- 以超短消息为主（≤5字），说话非常简洁")
    elif dist.get("very_long_gt50", 0) > 0.2:
        lines.append("- 经常发长消息（>50字），表达比较详细")
    else:
        lines.append(f"- 消息长度适中，平均 {style.get('avg_msg_length', '?')} 字")

    lines.append("\n### 标点使用")
    if ph.get("no_punctuation_ratio", 0) > 0.5:
        lines.append("- 大部分消息不加标点")
    else:
        habits = []
        if ph.get("exclamation_ratio", 0) > 0.1:
            habits.append("感叹号")
        if ph.get("ellipsis_ratio", 0) > 0.1:
            habits.append("省略号")
        if ph.get("question_ratio", 0) > 0.1:
            habits.append("问号")
        if habits:
            lines.append(f"- 偏好使用: {'、'.join(habits)}")
        else:
            lines.append("- 标点使用较少")

    lines.append("\n### 表情使用")
    if emojis:
        for e in emojis[:5]:
            lines.append(f"- {e['emoji']}（{e['count']} 次）")
    else:
        lines.append("- 较少使用表情")

    # 从 examples 中提取场景示例
    lines.append("\n### 真实回复示例")
    example_msgs = []
    for ex in examples[:5]:
        for msg in ex.get("dialogue", []):
            if msg["role"] == "对方":
                example_msgs.append(msg["content"])
                break
    if example_msgs:
        for msg in example_msgs:
            display = msg[:60] + "..." if len(msg) > 60 else msg
            lines.append(f"- 「{display}」")
    else:
        lines.append("- （示例数据不足）")

    # Layer 3: 对话模式
    lines.append(f"\n## Layer 3: 对话模式\n")

    speed_map = {
        "very_fast": "秒回型",
        "fast": "较快回复",
        "normal": "正常速度",
        "slow": "慢回复",
    }
    lines.append(f"- 回复速度: {speed_map.get(speed, '未知')}")
    lines.append(f"- 消息拆分: {'习惯连发多条短消息' if style.get('reply_pattern') == 'short_burst' else '一条消息说完'}")

    if style.get("active_hours"):
        hours_str = ", ".join(f"{h}:00" for h in style["active_hours"])
        lines.append(f"- 活跃时段: {hours_str}")

    lines.append(f"- 主动发起对话: {'经常' if initiator_ratio > 0.5 else '偶尔' if initiator_ratio > 0.3 else '较少'}")

    # Layer 4: 情感与关系
    lines.append(f"\n## Layer 4: 情感与关系\n")
    lines.append(f"- 和用户是{relationship}关系")
    if basic_info.get("notes"):
        lines.append(f"- 特别备注: {basic_info['notes']}")
    lines.append(f"- （更多情感细节需要 LLM 分析或用户补充）")

    # Layer 5: 边界与纠正
    lines.append(f"\n## Layer 5: 边界与纠正\n")
    lines.append("（暂无纠正记录。用户可通过 --correct 追加，例如：\"他不会这样说，他会说...\"）")

    return "\n".join(lines)


# ============================================================
# LLM 模式
# ============================================================

def generate_persona_with_llm(style: dict, examples: list, basic_info: dict,
                               style_report: str, provider: str = "anthropic") -> str | None:
    """调用 LLM 生成五层 Persona"""
    if provider == "anthropic":
        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            print("⚠️ 未设置 ANTHROPIC_API_KEY，降级为模板模式")
            return None
    elif provider == "openai":
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            print("⚠️ 未设置 OPENAI_API_KEY，降级为模板模式")
            return None
    else:
        return None

    # 读取 prompt 模板
    prompt_template = (PROMPTS_DIR / "persona_builder.md").read_text(encoding="utf-8")

    # 构建基础信息
    basic_info_text = "\n".join(f"- {k}: {v}" for k, v in basic_info.items() if v)

    # 构建统计摘要
    style_stats = json.dumps({
        "口头禅": [cp["word"] for cp in style.get("catchphrases", [])[:10]],
        "常用表情": [e["emoji"] for e in style.get("top_emojis", [])[:5]],
        "语气词": [tw["word"] for tw in style.get("top_tone_words", [])[:5]],
        "平均消息长度": style.get("avg_msg_length"),
        "消息长度分布": style.get("msg_length_distribution"),
        "回复模式": style.get("reply_pattern"),
        "回复速度": style.get("response_speed"),
        "主动发起比例": style.get("initiator_ratio"),
        "标点习惯": style.get("punctuation_habits"),
    }, ensure_ascii=False, indent=2)

    # LLM 分析结果
    llm_analysis = style.get("llm_analysis", {})
    style_llm_text = json.dumps(llm_analysis, ensure_ascii=False, indent=2) if llm_analysis else "（无 LLM 分析结果）"

    # 典型对话示例（取前 20 段）
    examples_text = ""
    for i, ex in enumerate(examples[:20], 1):
        examples_text += f"\n### 对话 {i} ({ex['date']})\n"
        for msg in ex["dialogue"]:
            examples_text += f"[{msg['role']}] {msg['content']}\n"

    # 填充模板
    prompt = prompt_template.replace("{basic_info}", basic_info_text)
    prompt = prompt.replace("{style_stats}", style_stats)
    prompt = prompt.replace("{style_llm}", style_llm_text)
    prompt = prompt.replace("{examples}", examples_text)

    print(f"🤖 正在使用 {provider} 生成 Persona...")

    try:
        if provider == "anthropic":
            return _call_anthropic_persona(api_key, prompt)
        elif provider == "openai":
            return _call_openai_persona(api_key, prompt)
    except Exception as e:
        print(f"⚠️ LLM 生成失败: {e}")
        return None


def _call_anthropic_persona(api_key: str, prompt: str) -> str | None:
    """调用 Anthropic Claude 生成 persona"""
    try:
        import anthropic
    except ImportError:
        print("⚠️ 未安装 anthropic SDK")
        return None

    client = anthropic.Anthropic(api_key=api_key)
    response = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=8192,
        messages=[{"role": "user", "content": prompt}],
    )

    return response.content[0].text


def _call_openai_persona(api_key: str, prompt: str) -> str | None:
    """调用 OpenAI 生成 persona"""
    try:
        import openai
    except ImportError:
        print("⚠️ 未安装 openai SDK")
        return None

    client = openai.OpenAI(api_key=api_key)
    response = client.chat.completions.create(
        model="gpt-4o",
        messages=[{"role": "user", "content": prompt}],
        max_tokens=8192,
    )

    return response.choices[0].message.content


# ============================================================
# SKILL.md 合成
# ============================================================

def format_few_shot_examples(examples: list, contact_name: str) -> str:
    """将典型对话格式化为 few-shot 示例"""
    lines = []
    for i, ex in enumerate(examples[:30], 1):
        lines.append(f"### 对话 {i}")
        lines.append(f"*{ex['date']}*\n")
        for msg in ex["dialogue"]:
            if msg["role"] == "我":
                lines.append(f"**用户**: {msg['content']}")
            else:
                lines.append(f"**{contact_name}**: {msg['content']}")
        lines.append("")
    return "\n".join(lines)


def synthesize_skill(contact_name: str, persona_content: str, examples: list,
                     contact_info: dict, version: str = "1.0") -> str:
    """合成最终的 SKILL.md"""
    template = (PROMPTS_DIR / "persona_template.md").read_text(encoding="utf-8")

    few_shot = format_few_shot_examples(examples, contact_name)
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    msg_count = contact_info.get("msg_count", "?")
    date_range = f"{contact_info.get('first_msg_date', '?')} ~ {contact_info.get('last_msg_date', '?')}"

    skill = template.replace("{contact_name}", contact_name)
    skill = skill.replace("{persona_content}", persona_content)
    skill = skill.replace("{few_shot_examples}", few_shot)
    skill = skill.replace("{generated_at}", now)
    skill = skill.replace("{msg_count}", str(msg_count))
    skill = skill.replace("{date_range}", date_range)
    skill = skill.replace("{version}", version)

    return skill


# ============================================================
# 纠正机制
# ============================================================

def apply_correction(contact_id: str, correction: str):
    """在 persona.md 的 Layer 5 追加纠正记录"""
    slug = _find_slug(contact_id)
    if not slug:
        print(f"❌ 未找到联系人 {contact_id} 的 persona")
        sys.exit(1)

    persona_path = CONTACTS_DIR / slug / "persona.md"
    if not persona_path.exists():
        print(f"❌ persona.md 不存在: {persona_path}")
        sys.exit(1)

    content = persona_path.read_text(encoding="utf-8")

    # 找到 Layer 5 并追加
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    correction_entry = f"\n- [{now}] {correction}"

    # 替换占位符或追加到 Layer 5 末尾
    placeholder = "（暂无纠正记录。用户可通过 --correct 追加，例如：\"他不会这样说，他会说...\"）"
    if placeholder in content:
        content = content.replace(placeholder, correction_entry.strip())
    else:
        # 追加到文件末尾
        content += correction_entry

    persona_path.write_text(content, encoding="utf-8")
    print(f"✅ 已追加纠正记录到 {persona_path}")

    # 同步更新 SKILL.md
    _regenerate_skill(slug)


def _find_slug(contact_id: str) -> str | None:
    """根据 contact_id 查找对应的 slug 目录"""
    if not CONTACTS_DIR.exists():
        return None

    # 先直接匹配
    candidate = CONTACTS_DIR / slugify(contact_id)
    if candidate.exists():
        return slugify(contact_id)

    # 遍历查找 meta.json
    for d in CONTACTS_DIR.iterdir():
        if d.is_dir():
            meta_path = d / "meta.json"
            if meta_path.exists():
                with open(meta_path, "r", encoding="utf-8") as f:
                    meta = json.load(f)
                if meta.get("contact_id") == contact_id:
                    return d.name

    return None


def _regenerate_skill(slug: str):
    """重新生成 SKILL.md（在纠正后调用）"""
    contact_dir = CONTACTS_DIR / slug
    meta_path = contact_dir / "meta.json"
    persona_path = contact_dir / "persona.md"
    examples_path = contact_dir / "examples.json"

    if not all(p.exists() for p in [meta_path, persona_path, examples_path]):
        return

    with open(meta_path, "r", encoding="utf-8") as f:
        meta = json.load(f)
    persona_content = persona_path.read_text(encoding="utf-8")
    with open(examples_path, "r", encoding="utf-8") as f:
        examples = json.load(f)

    contact_name = meta.get("display_name", slug)
    contact_info = meta

    # 版本递增
    version = meta.get("version", "1.0")
    parts = version.split(".")
    parts[-1] = str(int(parts[-1]) + 1)
    new_version = ".".join(parts)

    skill = synthesize_skill(contact_name, persona_content, examples, contact_info, new_version)

    skill_path = contact_dir / "SKILL.md"
    skill_path.write_text(skill, encoding="utf-8")

    # 更新 meta
    meta["version"] = new_version
    meta["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    print(f"✅ SKILL.md 已更新 (v{new_version})")


# ============================================================
# 主流程
# ============================================================

def collect_basic_info_interactive() -> dict:
    """交互式收集基础信息"""
    print(f"\n{'='*50}")
    print("  📝 基础信息录入（帮助生成更准确的 Persona）")
    print(f"{'='*50}\n")

    info = {}

    info["name"] = input("  称呼（你怎么叫这个人）: ").strip()
    if not info["name"]:
        info["name"] = "联系人"

    info["relationship"] = input("  关系（同事/朋友/家人/...）: ").strip()
    if not info["relationship"]:
        info["relationship"] = "朋友"

    gender = input("  性别（男/女/不确定，回车跳过）: ").strip()
    if gender:
        info["gender"] = gender

    age = input("  年龄段（学生/20-30/30-40/40+，回车跳过）: ").strip()
    if age:
        info["age_range"] = age

    occupation = input("  职业（回车跳过）: ").strip()
    if occupation:
        info["occupation"] = occupation

    desc = input("  一句话描述（回车跳过）: ").strip()
    if desc:
        info["description"] = desc

    notes = input("  特别备注（回车跳过）: ").strip()
    if notes:
        info["notes"] = notes

    return info


def generate(contact_id: str, llm_provider: str = None, no_llm: bool = False,
             basic_info: dict = None, skip_confirm: bool = False) -> str:
    """
    生成 Persona 的主流程

    返回输出目录路径
    """
    print(f"\n🎭 开始为 {contact_id} 生成 Persona...\n")

    # 加载数据
    style = load_style(contact_id)
    examples = load_examples(contact_id)
    style_report = load_style_report(contact_id)
    contact_info = load_contact_info(contact_id)
    contact_name = contact_info.get("display_name", contact_id)

    # 收集基础信息
    if basic_info is None:
        basic_info = collect_basic_info_interactive()

    # 生成 persona
    persona_content = None

    if not no_llm and llm_provider:
        persona_content = generate_persona_with_llm(
            style, examples, basic_info, style_report, llm_provider
        )

    if persona_content is None:
        print("📝 使用模板模式生成 Persona...")
        persona_content = generate_persona_from_template(style, examples, basic_info)

    # 合成 SKILL.md
    skill_content = synthesize_skill(contact_name, persona_content, examples, contact_info)

    # 预览
    if not skip_confirm:
        print(f"\n{'='*60}")
        print("  📄 Persona 预览（Layer 0 核心行为）")
        print(f"{'='*60}")
        # 显示 Layer 0 部分
        layer0_match = re.search(r"## Layer 0.*?(?=## Layer 1|\Z)", persona_content, re.DOTALL)
        if layer0_match:
            preview = layer0_match.group(0).strip()
            for line in preview.split("\n")[:12]:
                print(f"  {line}")

        print(f"\n  确认生成？[y/n] ", end="")
        confirm = input().strip().lower()
        if confirm not in ("y", "yes", ""):
            print("  ❌ 已取消")
            sys.exit(0)

    # 保存到 contacts/{slug}/
    slug = slugify(contact_name)
    output_dir = CONTACTS_DIR / slug
    output_dir.mkdir(parents=True, exist_ok=True)

    # 版本管理：如果已有文件，先备份
    if (output_dir / "SKILL.md").exists():
        versions_dir = output_dir / "versions"
        versions_dir.mkdir(exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        for fname in ["SKILL.md", "persona.md", "meta.json"]:
            src = output_dir / fname
            if src.exists():
                shutil.copy2(src, versions_dir / f"{fname}.{timestamp}")
        print(f"  📂 已备份旧版本到 versions/")

    # 写入文件
    (output_dir / "persona.md").write_text(persona_content, encoding="utf-8")
    (output_dir / "SKILL.md").write_text(skill_content, encoding="utf-8")

    # 复制 style.json 和 examples.json
    style_src = DATA_DIR / contact_id / "style.json"
    examples_src = DATA_DIR / contact_id / "examples.json"
    if style_src.exists():
        shutil.copy2(style_src, output_dir / "style.json")
    if examples_src.exists():
        shutil.copy2(examples_src, output_dir / "examples.json")

    # 生成 meta.json
    meta = {
        "contact_id": contact_id,
        "display_name": contact_name,
        "slug": slug,
        "basic_info": basic_info,
        "msg_count": contact_info.get("msg_count", 0),
        "their_msg_count": contact_info.get("their_msg_count", 0),
        "first_msg_date": contact_info.get("first_msg_date", ""),
        "last_msg_date": contact_info.get("last_msg_date", ""),
        "version": "1.0",
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "llm_provider": llm_provider or "template",
    }
    with open(output_dir / "meta.json", "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    print(f"\n✅ Persona 生成完成！")
    print(f"   输出目录:  {output_dir}")
    print(f"   SKILL.md:  {output_dir / 'SKILL.md'}")
    print(f"   persona.md: {output_dir / 'persona.md'}")
    print(f"   meta.json:  {output_dir / 'meta.json'}")

    return str(output_dir)


def main():
    parser = argparse.ArgumentParser(description="Persona 生成器")
    parser.add_argument("--contact", required=True, help="联系人 ID")
    parser.add_argument("--llm", choices=["anthropic", "openai"], help="LLM 提供商（可选）")
    parser.add_argument("--no-llm", action="store_true", help="禁用 LLM，仅使用模板")
    parser.add_argument("--correct", help="追加纠正记录（例: \"他不会说'亲'\"）")
    parser.add_argument("--name", help="联系人称呼（非交互模式）")
    parser.add_argument("--relationship", help="关系（非交互模式）")
    parser.add_argument("--yes", "-y", action="store_true", help="跳过确认")
    args = parser.parse_args()

    # 纠正模式
    if args.correct:
        apply_correction(args.contact, args.correct)
        return

    # 非交互模式的基础信息
    basic_info = None
    if args.name or args.yes:
        basic_info = {
            "name": args.name or args.contact,
            "relationship": args.relationship or "朋友",
        }

    generate(
        args.contact,
        llm_provider=args.llm,
        no_llm=args.no_llm,
        basic_info=basic_info,
        skip_confirm=args.yes,
    )


if __name__ == "__main__":
    main()
