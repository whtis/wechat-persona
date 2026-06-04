#!/usr/bin/env python3
"""
说话风格分析器

两阶段分析：
1. 统计分析（零 API 调用）— 词频、句长、表情、回复模式等
2. LLM 分析（可选）— 用 Claude/GPT 提取性格特征和说话习惯

输出：
- style.json — 结构化风格数据
- style_report.md — 人可读的风格分析报告
- examples.json — 精选典型对话（Top 50）
"""

import argparse
import json
import math
import os
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
PROMPTS_DIR = PROJECT_ROOT / "prompts"

# 中文停用词（常见的功能词，不代表个人风格）
STOP_WORDS = {
    "的", "了", "在", "是", "我", "你", "他", "她", "它", "们",
    "这", "那", "有", "就", "不", "也", "都", "会", "到", "说",
    "要", "和", "对", "啊", "吗", "吧", "呢", "呀", "嗯", "哦",
    "个", "上", "下", "去", "来", "把", "被", "让", "给", "从",
    "又", "还", "很", "太", "最", "比", "更", "但", "而", "却",
    "如果", "因为", "所以", "可以", "可能", "应该", "一个", "什么",
    "怎么", "为什么", "这个", "那个", "自己", "没有", "已经",
    "一下", "一些", "一点", "一样", "知道", "觉得", "看到",
}


def load_messages(contact_id: str, use_filtered: bool = True) -> list[dict]:
    """加载联系人消息（优先使用过滤后的版本）"""
    if use_filtered:
        msg_file = DATA_DIR / contact_id / "messages_filtered.jsonl"
        if not msg_file.exists():
            msg_file = DATA_DIR / contact_id / "messages.jsonl"
    else:
        msg_file = DATA_DIR / contact_id / "messages.jsonl"

    if not msg_file.exists():
        print(f"❌ 消息文件不存在: {msg_file}")
        sys.exit(1)

    messages = []
    with open(msg_file, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                messages.append(json.loads(line))

    return messages


def tokenize_chinese(text: str) -> list[str]:
    """
    简易中文分词（无第三方依赖）

    策略：按标点和空格分割，然后对中文文本做 bigram 切分，
    英文单词保持完整。这不如 jieba 精确，但对统计高频词够用。
    """
    tokens = []

    # 先分离中英文和数字
    segments = re.findall(r"[\u4e00-\u9fff]+|[a-zA-Z]+|[\d]+", text)

    for seg in segments:
        if re.match(r"[\u4e00-\u9fff]", seg):
            # 中文：提取 2-4 字的 ngram
            if len(seg) <= 4:
                tokens.append(seg)
            else:
                # bigram 切分
                for i in range(len(seg) - 1):
                    tokens.append(seg[i:i+2])
                # 也提取 trigram
                for i in range(len(seg) - 2):
                    tokens.append(seg[i:i+3])
        else:
            tokens.append(seg.lower())

    return tokens


# privacy_filter.py 注入的 PII 占位符，形如 [手机号]。
# 它们会被下面的方括号表情正则误抓，最终污染 top_emojis 和 style_report.md
# （会出现"他常用的表情是 [手机号]" 之类的输出），需要在抽取阶段排除。
# 同步源：tools/privacy_filter.py 的 PII_PATTERNS 与 blocked_word 占位符。
_PII_PLACEHOLDERS = frozenset({
    "[手机号]",
    "[身份证]",
    "[银行卡]",
    "[邮箱]",
    "[地址]",
    "[已屏蔽]",
})


def extract_emoji(text: str) -> list[str]:
    """提取消息中的 emoji 和表情标记"""
    emojis = []

    # Unicode emoji
    emoji_pattern = re.compile(
        "[\U0001F600-\U0001F64F"  # 表情符号
        "\U0001F300-\U0001F5FF"   # 符号和象形
        "\U0001F680-\U0001F6FF"   # 交通和地图
        "\U0001F1E0-\U0001F1FF"   # 旗帜
        "\U00002702-\U000027B0"
        "\U000024C2-\U0001F251"
        "\U0001F900-\U0001F9FF"   # 补充表情
        "\U0001FA00-\U0001FA6F"
        "\U0001FA70-\U0001FAFF"
        "]+",
        flags=re.UNICODE,
    )
    emojis.extend(emoji_pattern.findall(text))

    # 方括号表情 [微笑] [捂脸]
    bracket_emojis = [
        e for e in re.findall(r"\[[\u4e00-\u9fff\w]+\]", text)
        if e not in _PII_PLACEHOLDERS
    ]
    emojis.extend(bracket_emojis)

    return emojis


# ============================================================
# 阶段一：统计分析
# ============================================================

def statistical_analysis(messages: list[dict]) -> dict:
    """
    纯统计分析，零 API 调用

    分析维度：
    - 消息长度分布
    - 高频词 / 口头禅
    - Emoji 使用频率
    - 标点习惯
    - 回复模式
    - 活跃时段
    - 主动/被动比例
    """
    # 分离"对方的消息"和"我的消息"
    their_msgs = [m for m in messages if not m["is_sender"]]
    my_msgs = [m for m in messages if m["is_sender"]]

    if not their_msgs:
        print("⚠️ 没有对方的消息，无法分析风格")
        return {}

    their_texts = [m["content"] for m in their_msgs]

    # --- 消息长度分布 ---
    lengths = [len(t) for t in their_texts]
    avg_length = sum(lengths) / len(lengths)

    # 分桶统计
    short = sum(1 for l in lengths if l <= 5)      # ≤5字
    medium = sum(1 for l in lengths if 5 < l <= 20)  # 6-20字
    long = sum(1 for l in lengths if 20 < l <= 50)   # 21-50字
    very_long = sum(1 for l in lengths if l > 50)     # >50字
    total = len(lengths)

    length_distribution = {
        "short_le5": round(short / total, 3),
        "medium_6to20": round(medium / total, 3),
        "long_21to50": round(long / total, 3),
        "very_long_gt50": round(very_long / total, 3),
    }

    # --- 高频词 ---
    all_tokens = []
    for text in their_texts:
        all_tokens.extend(tokenize_chinese(text))

    # 过滤停用词和单字
    filtered_tokens = [t for t in all_tokens if t not in STOP_WORDS and len(t) >= 2]
    word_freq = Counter(filtered_tokens)
    top_words = word_freq.most_common(30)

    # --- 口头禅提取 ---
    # 口头禅 = 在对方消息中高频出现的词/短语
    # 用一个简单的 TF-IDF 思路：在对方消息中频率高，但在"我"的消息中频率低
    my_tokens = []
    for text in [m["content"] for m in my_msgs]:
        my_tokens.extend(tokenize_chinese(text))
    my_freq = Counter(my_tokens)

    catchphrases = []
    for word, count in word_freq.most_common(100):
        if count < 3:
            break
        # 计算 "口头禅度"：对方使用次数 / (我的使用次数 + 1)
        my_count = my_freq.get(word, 0)
        score = count / (my_count + 1)
        if score >= 2.0:  # 对方使用频率是我的 2 倍以上
            catchphrases.append({"word": word, "count": count, "score": round(score, 1)})

    catchphrases.sort(key=lambda x: x["score"], reverse=True)
    catchphrases = catchphrases[:15]

    # --- Emoji 使用 ---
    emoji_counter = Counter()
    for text in their_texts:
        emojis = extract_emoji(text)
        emoji_counter.update(emojis)

    top_emojis = emoji_counter.most_common(10)

    # --- 标点习惯 ---
    exclamation = sum(1 for t in their_texts if re.search(r"[！!]", t))
    ellipsis = sum(1 for t in their_texts if re.search(r"[…\.]{2,}|。{2,}", t))
    question = sum(1 for t in their_texts if re.search(r"[？?]", t))
    no_punctuation = sum(1 for t in their_texts if not re.search(r"[。！？…，、；：!?.,;:]$", t.rstrip()))

    punctuation_habits = {
        "exclamation_ratio": round(exclamation / total, 3),
        "ellipsis_ratio": round(ellipsis / total, 3),
        "question_ratio": round(question / total, 3),
        "no_punctuation_ratio": round(no_punctuation / total, 3),
    }

    # --- 回复模式 ---
    # 检测"连发"模式：对方连续发送多条消息（间隔<30秒）
    burst_count = 0
    single_count = 0
    i = 0
    while i < len(their_msgs):
        burst = 1
        while (i + burst < len(their_msgs) and
               their_msgs[i + burst]["timestamp"] - their_msgs[i + burst - 1]["timestamp"] < 30):
            burst += 1
        if burst >= 3:
            burst_count += 1
        else:
            single_count += 1
        i += burst

    reply_pattern = "short_burst" if burst_count > single_count * 0.3 else "single_message"

    # --- 活跃时段 ---
    hour_counter = Counter()
    for msg in their_msgs:
        hour = datetime.fromtimestamp(msg["timestamp"]).hour
        hour_counter[hour] += 1

    # 取消息最多的时段
    active_hours = [h for h, _ in hour_counter.most_common(6)]
    active_hours.sort()

    # --- 主动发起比例 ---
    # "主动发起" = 对话沉寂 >30分钟 后，对方先说话
    initiator_count = 0
    total_conversations = 0
    prev_time = 0
    for msg in messages:
        if msg["timestamp"] - prev_time > 1800:  # 30 分钟间隔算新对话
            total_conversations += 1
            if not msg["is_sender"]:
                initiator_count += 1
        prev_time = msg["timestamp"]

    initiator_ratio = round(initiator_count / max(total_conversations, 1), 3)

    # --- 回复速度 ---
    response_times = []
    for i in range(1, len(messages)):
        if messages[i]["is_sender"] == 0 and messages[i-1]["is_sender"] == 1:
            # 我发消息后，对方回复的间隔
            gap = messages[i]["timestamp"] - messages[i-1]["timestamp"]
            if 0 < gap < 3600:  # 只统计 1 小时内的回复
                response_times.append(gap)

    if response_times:
        avg_response = sum(response_times) / len(response_times)
        median_response = sorted(response_times)[len(response_times) // 2]
        if median_response < 60:
            response_speed = "very_fast"
        elif median_response < 300:
            response_speed = "fast"
        elif median_response < 900:
            response_speed = "normal"
        else:
            response_speed = "slow"
    else:
        avg_response = 0
        median_response = 0
        response_speed = "unknown"

    # --- 语气词统计 ---
    tone_words = ["哈哈", "哈哈哈", "hh", "hhh", "嗯嗯", "好的",
                  "好吧", "好叭", "行吧", "绝了", "牛", "6",
                  "啊啊啊", "哇", "卧槽", "我靠", "真的假的",
                  "哦哦", "嘻嘻", "呜呜", "555", "orz", "OK",
                  "ok", "okok", "好好好", "是的", "对对对", "没错"]
    tone_counter = Counter()
    for text in their_texts:
        for tw in tone_words:
            if tw in text:
                tone_counter[tw] += text.count(tw)

    top_tone_words = tone_counter.most_common(10)

    # 组装结果
    style = {
        "msg_count": {
            "total": len(messages),
            "theirs": len(their_msgs),
            "mine": len(my_msgs),
        },
        "avg_msg_length": round(avg_length, 1),
        "msg_length_distribution": length_distribution,
        "top_words": [{"word": w, "count": c} for w, c in top_words],
        "catchphrases": catchphrases,
        "top_emojis": [{"emoji": e, "count": c} for e, c in top_emojis],
        "punctuation_habits": punctuation_habits,
        "top_tone_words": [{"word": w, "count": c} for w, c in top_tone_words],
        "reply_pattern": reply_pattern,
        "active_hours": active_hours,
        "response_speed": response_speed,
        "avg_response_seconds": round(avg_response, 1),
        "median_response_seconds": round(median_response, 1),
        "initiator_ratio": initiator_ratio,
    }

    return style


# ============================================================
# 典型对话精选
# ============================================================

def select_typical_conversations(messages: list[dict], style: dict, top_n: int = 50) -> list[dict]:
    """
    精选典型对话

    1. 按时间窗口（5分钟间隔）将消息分组为对话片段
    2. 对每个片段打风格得分
    3. 按得分排序，选 Top N，确保时间分散
    """
    if not messages:
        return []

    # 提取口头禅和高频 emoji 用于打分
    catchphrase_words = {cp["word"] for cp in style.get("catchphrases", [])}
    emoji_set = {e["emoji"] for e in style.get("top_emojis", [])}
    avg_length = style.get("avg_msg_length", 15)

    # 步骤 1：按 5 分钟间隔分组
    conversations = []
    current_conv = []
    for msg in messages:
        if current_conv and msg["timestamp"] - current_conv[-1]["timestamp"] > 300:
            if current_conv:
                conversations.append(current_conv)
            current_conv = []
        current_conv.append(msg)
    if current_conv:
        conversations.append(current_conv)

    # 步骤 2：打分
    scored = []
    for conv in conversations:
        # 至少要有一问一答（双方都有消息）
        has_both = any(m["is_sender"] for m in conv) and any(not m["is_sender"] for m in conv)

        their_texts = [m["content"] for m in conv if not m["is_sender"]]
        if not their_texts:
            continue

        score = 0

        # 有完整一问一答 +3
        if has_both:
            score += 3

        # 包含口头禅 +2（每个不同的口头禅 +2）
        for text in their_texts:
            for cp in catchphrase_words:
                if cp in text:
                    score += 2
                    break

        # 包含 emoji +1
        for text in their_texts:
            for em in emoji_set:
                if em in text:
                    score += 1
                    break

        # 消息长度接近平均值 +1
        avg_conv_len = sum(len(t) for t in their_texts) / len(their_texts)
        if 0.5 * avg_length <= avg_conv_len <= 2 * avg_length:
            score += 1

        # 对话片段长度适中（3-10条）+1
        if 3 <= len(conv) <= 10:
            score += 1

        # 对话不要太长，限制 15 条以内便于展示
        display_conv = conv[:15]

        scored.append({
            "score": score,
            "timestamp": conv[0]["timestamp"],
            "date": datetime.fromtimestamp(conv[0]["timestamp"]).strftime("%Y-%m-%d"),
            "messages": display_conv,
        })

    # 步骤 3：排序 + 去重（确保不同日期的多样性）
    scored.sort(key=lambda x: x["score"], reverse=True)

    selected = []
    selected_dates = Counter()

    for conv in scored:
        if len(selected) >= top_n:
            break
        # 同一天最多选 5 段
        date = conv["date"]
        if selected_dates[date] >= 5:
            continue
        selected.append(conv)
        selected_dates[date] += 1

    # 按时间排序
    selected.sort(key=lambda x: x["timestamp"])

    # 格式化为 few-shot 对话对
    examples = []
    for conv in selected:
        formatted = []
        for msg in conv["messages"]:
            role = "我" if msg["is_sender"] else "对方"
            dt = datetime.fromtimestamp(msg["timestamp"]).strftime("%H:%M")
            formatted.append({
                "role": role,
                "time": dt,
                "content": msg["content"],
            })
        examples.append({
            "date": conv["date"],
            "score": conv["score"],
            "dialogue": formatted,
        })

    return examples


# ============================================================
# 阶段二：LLM 分析（可选）
# ============================================================

def llm_analysis(messages: list[dict], style: dict, provider: str = "anthropic") -> dict | None:
    """
    用 LLM 分析说话风格

    抽样 300 条有代表性的消息，使用 prompts/style_analyzer.md 模板
    """
    # 检查 API key
    if provider == "anthropic":
        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            print("⚠️ 未设置 ANTHROPIC_API_KEY，跳过 LLM 分析")
            return None
    elif provider == "openai":
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            print("⚠️ 未设置 OPENAI_API_KEY，跳过 LLM 分析")
            return None
    else:
        print(f"⚠️ 不支持的 LLM 提供商: {provider}")
        return None

    # 抽样消息
    their_msgs = [m for m in messages if not m["is_sender"]]
    sample_size = min(300, len(their_msgs))

    # 均匀抽样：从不同时间段各取一些
    step = max(1, len(their_msgs) // sample_size)
    sampled = [their_msgs[i] for i in range(0, len(their_msgs), step)][:sample_size]

    # 构建消息样本文本
    message_samples = "\n".join(
        f"[{datetime.fromtimestamp(m['timestamp']).strftime('%Y-%m-%d %H:%M')}] {m['content']}"
        for m in sampled
    )

    # 统计摘要
    stats_summary = json.dumps({
        "总消息数": style["msg_count"]["theirs"],
        "平均消息长度": style["avg_msg_length"],
        "消息长度分布": style["msg_length_distribution"],
        "回复模式": style["reply_pattern"],
        "回复速度": style["response_speed"],
        "口头禅": [cp["word"] for cp in style["catchphrases"][:10]],
        "常用表情": [e["emoji"] for e in style["top_emojis"][:5]],
    }, ensure_ascii=False, indent=2)

    # 读取 prompt 模板
    prompt_template = (PROMPTS_DIR / "style_analyzer.md").read_text(encoding="utf-8")
    prompt = prompt_template.replace("{stats_summary}", stats_summary).replace("{message_samples}", message_samples)

    print(f"🤖 正在使用 {provider} 进行 LLM 风格分析...")

    try:
        if provider == "anthropic":
            return _call_anthropic(api_key, prompt)
        elif provider == "openai":
            return _call_openai(api_key, prompt)
    except Exception as e:
        print(f"⚠️ LLM 分析失败: {e}")
        return None


def _call_anthropic(api_key: str, prompt: str) -> dict | None:
    """调用 Anthropic Claude API"""
    try:
        import anthropic
    except ImportError:
        print("⚠️ 未安装 anthropic SDK，请运行: pip install anthropic")
        return None

    client = anthropic.Anthropic(api_key=api_key)
    response = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=4096,
        messages=[{"role": "user", "content": prompt}],
    )

    text = response.content[0].text

    # 尝试从回复中提取 JSON
    return _extract_json(text)


def _call_openai(api_key: str, prompt: str) -> dict | None:
    """调用 OpenAI API"""
    try:
        import openai
    except ImportError:
        print("⚠️ 未安装 openai SDK，请运行: pip install openai")
        return None

    client = openai.OpenAI(api_key=api_key)
    response = client.chat.completions.create(
        model="gpt-4o",
        messages=[{"role": "user", "content": prompt}],
        max_tokens=4096,
    )

    text = response.choices[0].message.content

    return _extract_json(text)


def _extract_json(text: str) -> dict | None:
    """从 LLM 回复中提取 JSON"""
    # 尝试找到 JSON 代码块
    json_match = re.search(r"```(?:json)?\s*\n(.*?)\n```", text, re.DOTALL)
    if json_match:
        try:
            return json.loads(json_match.group(1))
        except json.JSONDecodeError:
            pass

    # 尝试直接解析整段文本
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # 返回原始文本作为 fallback
    return {"raw_analysis": text}


# ============================================================
# 生成报告
# ============================================================

def generate_style_report(style: dict, llm_result: dict | None = None) -> str:
    """生成人可读的风格分析报告"""
    lines = []
    lines.append("# 风格分析报告\n")

    # 基础统计
    mc = style["msg_count"]
    lines.append(f"## 基础统计\n")
    lines.append(f"- 总消息数: {mc['total']}（对方 {mc['theirs']}，我 {mc['mine']}）")
    lines.append(f"- 平均消息长度: {style['avg_msg_length']} 字")
    lines.append(f"- 回复速度: {style['response_speed']}（中位数 {style['median_response_seconds']}秒）")
    lines.append(f"- 主动发起对话比例: {style['initiator_ratio']}")
    lines.append(f"- 回复模式: {'连发多条短消息' if style['reply_pattern'] == 'short_burst' else '单条回复'}")

    # 消息长度分布
    dist = style["msg_length_distribution"]
    lines.append(f"\n## 消息长度分布\n")
    lines.append(f"- ≤5字（超短）: {dist['short_le5']:.1%}")
    lines.append(f"- 6-20字（短）: {dist['medium_6to20']:.1%}")
    lines.append(f"- 21-50字（中）: {dist['long_21to50']:.1%}")
    lines.append(f"- >50字（长）: {dist['very_long_gt50']:.1%}")

    # 口头禅
    if style["catchphrases"]:
        lines.append(f"\n## 口头禅\n")
        for cp in style["catchphrases"][:10]:
            lines.append(f"- 「{cp['word']}」 出现 {cp['count']} 次（特征度 {cp['score']}）")

    # 高频词
    if style["top_words"]:
        lines.append(f"\n## 高频词 Top 20\n")
        for w in style["top_words"][:20]:
            lines.append(f"- {w['word']}: {w['count']} 次")

    # 表情
    if style["top_emojis"]:
        lines.append(f"\n## 常用表情\n")
        for e in style["top_emojis"]:
            lines.append(f"- {e['emoji']}: {e['count']} 次")

    # 语气词
    if style["top_tone_words"]:
        lines.append(f"\n## 常用语气词\n")
        for tw in style["top_tone_words"]:
            lines.append(f"- {tw['word']}: {tw['count']} 次")

    # 标点习惯
    ph = style["punctuation_habits"]
    lines.append(f"\n## 标点习惯\n")
    lines.append(f"- 感叹号: {ph['exclamation_ratio']:.1%}")
    lines.append(f"- 省略号: {ph['ellipsis_ratio']:.1%}")
    lines.append(f"- 问号: {ph['question_ratio']:.1%}")
    lines.append(f"- 无标点: {ph['no_punctuation_ratio']:.1%}")

    # 活跃时段
    if style["active_hours"]:
        hours_str = ", ".join(f"{h}:00" for h in style["active_hours"])
        lines.append(f"\n## 活跃时段\n")
        lines.append(f"- {hours_str}")

    # LLM 分析
    if llm_result:
        lines.append(f"\n## LLM 风格分析\n")
        if "raw_analysis" in llm_result:
            lines.append(llm_result["raw_analysis"])
        else:
            if llm_result.get("overall_summary"):
                lines.append(f"### 整体总结\n")
                lines.append(llm_result["overall_summary"])

            if llm_result.get("unique_behaviors"):
                lines.append(f"\n### 独特行为\n")
                for ub in llm_result["unique_behaviors"]:
                    lines.append(f"- {ub.get('behavior', '')}")
                    if ub.get("evidence"):
                        lines.append(f"  证据: 「{ub['evidence']}」")

            if llm_result.get("situational_responses"):
                lines.append(f"\n### 场景化回复\n")
                sr = llm_result["situational_responses"]
                label_map = {
                    "dodge_question": "回避问题",
                    "good_news": "好消息",
                    "bad_news": "坏消息",
                    "casual_chat": "闲聊",
                    "serious_talk": "正经讨论",
                }
                for key, label in label_map.items():
                    if sr.get(key):
                        lines.append(f"- **{label}**: {sr[key]}")

    return "\n".join(lines)


# ============================================================
# 主流程
# ============================================================

def analyze(contact_id: str, llm_provider: str = None, no_llm: bool = False, merge: bool = False) -> dict:
    """
    执行完整的风格分析流程

    返回 style 数据
    """
    print(f"\n📊 开始分析联系人 {contact_id} 的风格...\n")

    messages = load_messages(contact_id)
    print(f"   加载了 {len(messages)} 条消息")

    # 阶段一：统计分析
    print(f"\n📈 阶段一：统计分析...")
    style = statistical_analysis(messages)

    if not style:
        print("❌ 统计分析失败")
        sys.exit(1)

    print(f"   ✅ 统计分析完成")

    # 精选典型对话
    print(f"\n🎯 精选典型对话...")
    examples = select_typical_conversations(messages, style)
    print(f"   ✅ 精选了 {len(examples)} 段典型对话")

    # 阶段二：LLM 分析（可选）
    llm_result = None
    if not no_llm and llm_provider:
        llm_result = llm_analysis(messages, style, llm_provider)
        if llm_result:
            print(f"   ✅ LLM 分析完成")

    # 合并模式：读取已有 style 并合并
    if merge:
        existing_style_path = DATA_DIR / contact_id / "style.json"
        if existing_style_path.exists():
            with open(existing_style_path, "r", encoding="utf-8") as f:
                existing = json.load(f)
            print(f"   📂 合并已有风格数据")
            # 简单策略：用新数据覆盖，但保留 LLM 分析结果
            if not llm_result and existing.get("llm_analysis"):
                llm_result = existing["llm_analysis"]

    # 生成报告
    report = generate_style_report(style, llm_result)

    # 保存
    output_dir = DATA_DIR / contact_id
    output_dir.mkdir(exist_ok=True)

    # 保存 style.json
    style_data = {**style}
    if llm_result:
        style_data["llm_analysis"] = llm_result

    with open(output_dir / "style.json", "w", encoding="utf-8") as f:
        json.dump(style_data, f, ensure_ascii=False, indent=2)

    # 保存 style_report.md
    with open(output_dir / "style_report.md", "w", encoding="utf-8") as f:
        f.write(report)

    # 保存 examples.json
    with open(output_dir / "examples.json", "w", encoding="utf-8") as f:
        json.dump(examples, f, ensure_ascii=False, indent=2)

    print(f"\n✅ 风格分析完成！")
    print(f"   style.json:        {output_dir / 'style.json'}")
    print(f"   style_report.md:   {output_dir / 'style_report.md'}")
    print(f"   examples.json:     {output_dir / 'examples.json'} ({len(examples)} 段对话)")

    return style_data


def main():
    parser = argparse.ArgumentParser(description="说话风格分析器")
    parser.add_argument("--contact", required=True, help="联系人 ID")
    parser.add_argument("--llm", choices=["anthropic", "openai"], help="LLM 提供商（可选）")
    parser.add_argument("--no-llm", action="store_true", help="禁用 LLM 分析，仅统计分析")
    parser.add_argument("--merge", action="store_true", help="合并已有风格数据（增量更新）")
    args = parser.parse_args()

    analyze(args.contact, llm_provider=args.llm, no_llm=args.no_llm, merge=args.merge)


if __name__ == "__main__":
    main()
