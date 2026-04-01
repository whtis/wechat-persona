#!/usr/bin/env python3
"""
PII 隐私过滤器

自动移除聊天记录中的敏感信息：
- 手机号
- 身份证号
- 银行卡号
- 邮箱
- 地址
- 自定义屏蔽词

替换为占位符（如 [手机号]），并记录过滤统计。
"""

import argparse
import json
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"


# PII 正则模式
PII_PATTERNS = [
    # 手机号：1开头的11位数字，支持带空格/横线分隔
    (
        "phone",
        "[手机号]",
        re.compile(r"(?<!\d)1[3-9]\d[\s-]?\d{4}[\s-]?\d{4}(?!\d)"),
    ),
    # 身份证号：18位，最后一位可以是X
    (
        "id_card",
        "[身份证]",
        re.compile(r"(?<!\d)\d{6}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"),
    ),
    # 银行卡号：16-19位数字，支持空格分隔
    (
        "bank_card",
        "[银行卡]",
        re.compile(r"(?<!\d)\d{4}[\s-]?\d{4}[\s-]?\d{4}[\s-]?\d{4}(?:[\s-]?\d{1,3})?(?!\d)"),
    ),
    # 邮箱
    (
        "email",
        "[邮箱]",
        re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}"),
    ),
    # 地址：包含省/市/区/路/号/楼/室等关键词的连续文本
    (
        "address",
        "[地址]",
        re.compile(
            r"(?:"
            r"[\u4e00-\u9fff]{2,}(?:省|市|区|县|镇|乡|村|街道)"
            r"[\u4e00-\u9fff\d]*(?:路|街|道|巷|弄|里)"
            r"[\u4e00-\u9fff\d]*(?:号|幢|栋|楼|层|室|单元|期)"
            r"[\u4e00-\u9fff\d]*"
            r")"
        ),
    ),
]


def load_blocked_words(path: Path = None) -> list[str]:
    """加载自定义屏蔽词列表"""
    if path is None:
        path = PROJECT_ROOT / "blocked_words.txt"

    if not path.exists():
        return []

    words = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            word = line.strip()
            if word and not word.startswith("#"):
                words.append(word)

    if words:
        print(f"📝 已加载 {len(words)} 个自定义屏蔽词")
    return words


def filter_message(content: str, blocked_words: list[str] = None) -> tuple[str, dict]:
    """
    过滤单条消息中的 PII 信息

    返回: (过滤后的内容, 过滤统计 {类型: 匹配数})
    """
    stats = {}
    filtered = content

    # 正则匹配过滤
    for name, placeholder, pattern in PII_PATTERNS:
        matches = pattern.findall(filtered)
        if matches:
            stats[name] = len(matches)
            filtered = pattern.sub(placeholder, filtered)

    # 自定义屏蔽词
    if blocked_words:
        for word in blocked_words:
            if word in filtered:
                count = filtered.count(word)
                stats["blocked_word"] = stats.get("blocked_word", 0) + count
                filtered = filtered.replace(word, "[已屏蔽]")

    return filtered, stats


def filter_messages(messages: list[dict], blocked_words: list[str] = None) -> tuple[list[dict], dict]:
    """
    批量过滤消息列表

    返回: (过滤后的消息列表, 汇总统计)
    """
    filtered_messages = []
    total_stats = {}
    filtered_count = 0

    for msg in messages:
        filtered_content, stats = filter_message(msg["content"], blocked_words)

        new_msg = msg.copy()
        new_msg["content"] = filtered_content
        filtered_messages.append(new_msg)

        if stats:
            filtered_count += 1
            for key, count in stats.items():
                total_stats[key] = total_stats.get(key, 0) + count

    summary = {
        "total_messages": len(messages),
        "filtered_messages": filtered_count,
        "details": total_stats,
    }

    return filtered_messages, summary


def filter_contact_messages(contact_id: str, blocked_words_path: str = None) -> tuple[list[dict], dict]:
    """
    过滤指定联系人的全部消息

    读取 data/{contact_id}/messages.jsonl，过滤后保存到
    data/{contact_id}/messages_filtered.jsonl
    """
    msg_file = DATA_DIR / contact_id / "messages.jsonl"
    if not msg_file.exists():
        print(f"❌ 消息文件不存在: {msg_file}")
        sys.exit(1)

    # 加载消息
    messages = []
    with open(msg_file, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                messages.append(json.loads(line))

    # 加载屏蔽词
    bw_path = Path(blocked_words_path) if blocked_words_path else None
    blocked_words = load_blocked_words(bw_path)

    # 过滤
    filtered_messages, summary = filter_messages(messages, blocked_words)

    # 保存过滤后的消息
    output_file = DATA_DIR / contact_id / "messages_filtered.jsonl"
    with open(output_file, "w", encoding="utf-8") as f:
        for msg in filtered_messages:
            f.write(json.dumps(msg, ensure_ascii=False) + "\n")

    # 保存过滤统计
    stats_file = DATA_DIR / contact_id / "filter_stats.json"
    with open(stats_file, "w", encoding="utf-8") as f:
        json.dump(summary, ensure_ascii=False, indent=2, fp=f)

    print(f"\n🔒 隐私过滤完成")
    print(f"   总消息数: {summary['total_messages']}")
    print(f"   过滤消息数: {summary['filtered_messages']}")
    if summary["details"]:
        print(f"   过滤详情:")
        label_map = {
            "phone": "手机号",
            "id_card": "身份证",
            "bank_card": "银行卡",
            "email": "邮箱",
            "address": "地址",
            "blocked_word": "屏蔽词",
        }
        for key, count in summary["details"].items():
            label = label_map.get(key, key)
            print(f"     - {label}: {count} 处")
    print(f"   输出文件: {output_file}")

    return filtered_messages, summary


def main():
    parser = argparse.ArgumentParser(description="PII 隐私过滤器")
    parser.add_argument("--contact", required=True, help="联系人 ID（contact_id）")
    parser.add_argument("--blocked-words", help="自定义屏蔽词文件路径")
    args = parser.parse_args()

    filter_contact_messages(args.contact, args.blocked_words)


if __name__ == "__main__":
    main()
