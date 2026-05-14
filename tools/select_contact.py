#!/usr/bin/env python3
"""
交互式联系人选择器

从 contacts_index.json 读取联系人列表，提供：
- 按消息数排序展示
- 关键词搜索（模糊匹配昵称/备注名）
- 选择后预览消息统计和示例消息
- 确认后输出 contact_id
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"


def load_contacts_index() -> list[dict]:
    """加载联系人索引"""
    index_path = DATA_DIR / "contacts_index.json"
    if not index_path.exists():
        print("❌ 联系人索引不存在，请先运行 import_chat.py 导入数据")
        sys.exit(1)

    with open(index_path, "r", encoding="utf-8") as f:
        return json.load(f)


def display_contacts(contacts: list[dict], page_size: int = 20):
    """分页显示联系人列表"""
    total = len(contacts)
    page = 0
    total_pages = (total + page_size - 1) // page_size

    while True:
        start = page * page_size
        end = min(start + page_size, total)

        print(f"\n{'='*60}")
        print(f"  联系人列表（第 {page+1}/{total_pages} 页，共 {total} 人）")
        print(f"{'='*60}")
        print(f"  {'序号':<6s} {'名称':<20s} {'消息数':>8s}  {'最后聊天':>12s}")
        print(f"  {'-'*54}")

        for i in range(start, end):
            c = contacts[i]
            print(f"  {i+1:<6d} {c['display_name']:<20s} {c['msg_count']:>8d}  {c['last_msg_date']:>12s}")

        print(f"\n  操作: [序号] 选择 | [n] 下一页 | [p] 上一页 | [s] 搜索 | [q] 退出")

        choice = input("\n  请输入: ").strip().lower()

        if choice == "q":
            print("👋 已退出")
            sys.exit(0)
        elif choice == "n":
            if page < total_pages - 1:
                page += 1
            else:
                print("  ⚠️ 已是最后一页")
        elif choice == "p":
            if page > 0:
                page -= 1
            else:
                print("  ⚠️ 已是第一页")
        elif choice == "s":
            keyword = input("  搜索关键词: ").strip()
            if keyword:
                results = search_contacts(contacts, keyword)
                if results:
                    print(f"\n  🔍 搜索 \"{keyword}\"，找到 {len(results)} 个结果:")
                    return display_contacts(results, page_size)
                else:
                    print(f"  ⚠️ 未找到包含 \"{keyword}\" 的联系人")
        elif choice.isdigit():
            idx = int(choice) - 1
            if 0 <= idx < total:
                return contacts[idx]
            else:
                print(f"  ⚠️ 无效序号，请输入 1-{total}")
        else:
            print("  ⚠️ 无效输入")


def search_contacts(contacts: list[dict], keyword: str) -> list[dict]:
    """模糊搜索联系人"""
    keyword = keyword.lower()
    results = []
    for c in contacts:
        # 搜索昵称、备注名、contact_id
        searchable = f"{c.get('nickname', '')} {c.get('remark', '')} {c.get('display_name', '')} {c.get('contact_id', '')}".lower()
        if keyword in searchable:
            results.append(c)
    return results


def preview_contact(contact: dict) -> bool:
    """预览联系人详情，返回是否确认选择"""
    contact_id = contact["contact_id"]
    msg_file = DATA_DIR / contact_id / "messages.jsonl"

    print(f"\n{'='*60}")
    print(f"  📋 联系人详情: {contact['display_name']}")
    print(f"{'='*60}")
    print(f"  昵称:     {contact.get('nickname', '-')}")
    print(f"  备注:     {contact.get('remark', '-')}")
    print(f"  总消息数: {contact['msg_count']}")
    print(f"  对方消息: {contact.get('their_msg_count', '-')}")
    print(f"  时间范围: {contact['first_msg_date']} ~ {contact['last_msg_date']}")

    # 加载示例消息
    if msg_file.exists():
        messages = []
        with open(msg_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    messages.append(json.loads(line))

        # 显示最近 5 条对方的消息
        their_msgs = [m for m in messages if not m["is_sender"]]
        recent = their_msgs[-5:] if len(their_msgs) >= 5 else their_msgs
        if recent:
            print(f"\n  📝 对方最近消息示例:")
            for msg in recent:
                dt = datetime.fromtimestamp(msg["timestamp"]).strftime("%m-%d %H:%M")
                content = msg["content"][:50]
                if len(msg["content"]) > 50:
                    content += "..."
                print(f"    [{dt}] {content}")

        # 消息数量建议
        if contact.get("their_msg_count", 0) < 50:
            print(f"\n  ⚠️ 对方消息不足 50 条，生成的 persona 质量可能较低")
        elif contact.get("their_msg_count", 0) < 200:
            print(f"\n  💡 对方消息 {contact.get('their_msg_count', 0)} 条，可以生成基础 persona")
        else:
            print(f"\n  ✅ 对方消息充足，适合生成高质量 persona")

    print(f"\n  确认选择 {contact['display_name']}？[y/n] ", end="")
    confirm = input().strip().lower()
    return confirm in ("y", "yes", "")


def select_contact_interactive() -> dict | None:
    """交互式选择联系人，返回选中的联系人信息"""
    contacts = load_contacts_index()

    if not contacts:
        print("❌ 联系人列表为空，请先导入数据")
        sys.exit(1)

    print(f"📂 已加载 {len(contacts)} 个联系人")

    while True:
        selected = display_contacts(contacts)
        if selected and preview_contact(selected):
            print(f"\n✅ 已选择: {selected['display_name']} ({selected['contact_id']})")
            return selected
        else:
            print("  ↩️ 返回列表重新选择")


def main():
    parser = argparse.ArgumentParser(description="交互式联系人选择器")
    parser.add_argument("--search", help="直接搜索关键词（非交互模式）")
    parser.add_argument("--list", action="store_true", help="仅列出联系人（非交互模式）")
    parser.add_argument("--top", type=int, default=20, help="列出 Top N 联系人（默认 20）")
    args = parser.parse_args()

    contacts = load_contacts_index()

    if args.list:
        # 非交互模式：直接列出
        for i, c in enumerate(contacts[:args.top], 1):
            print(f"{i:3d}. {c['display_name']:<20s} {c['msg_count']:>6d} 条  ({c['first_msg_date']} ~ {c['last_msg_date']})")
        return

    if args.search:
        # 非交互模式：搜索并输出
        results = search_contacts(contacts, args.search)
        if results:
            for i, c in enumerate(results, 1):
                print(f"{i:3d}. {c['display_name']:<20s} {c['msg_count']:>6d} 条  {c['contact_id']}")
        else:
            print(f"未找到包含 \"{args.search}\" 的联系人")
        return

    # 交互模式
    result = select_contact_interactive()
    if result:
        # 输出 contact_id 供其他工具使用
        print(f"\ncontact_id={result['contact_id']}")


if __name__ == "__main__":
    main()
