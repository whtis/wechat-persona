#!/usr/bin/env python3
"""
微信聊天记录导入工具

支持三种数据源格式：
1. wechat-decrypt 解密后的 SQLite 数据库（MSG + Contact 表）
2. WeFlow 导出的 JSON 文件
3. WechatExporter 导出的 TXT 文件

输出：
- data/contacts_index.json — 联系人索引
- data/{contact_id}/messages.jsonl — 按联系人分组的消息
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree

# 项目根目录
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"


def ensure_data_dir():
    """确保数据目录存在"""
    DATA_DIR.mkdir(exist_ok=True)


def parse_emoji_from_xml(content: str) -> str:
    """从表情消息的 XML 中提取 emoji 描述"""
    try:
        root = ElementTree.fromstring(content)
        emoji = root.find(".//emoji")
        if emoji is not None:
            # 优先取 emoji 描述文字
            desc = emoji.get("productid", "") or emoji.get("md5", "")
            return f"[表情:{desc}]" if desc else "[表情]"
    except (ElementTree.ParseError, Exception):
        pass
    return "[表情]"


# ============================================================
# 格式 1: wechat-decrypt 解密后的 SQLite 数据库
# ============================================================

def import_from_sqlite(db_path: str, append: bool = False) -> dict:
    """
    从 wechat-decrypt 解密后的 SQLite 数据库导入

    数据库结构：
    - MSG 表: localId, TalkerId, Type, Content, CreateTime, IsSender, StrTalker
    - Contact 表: UserName, NickName, Remark
    """
    db_path = Path(db_path)
    if not db_path.exists():
        print(f"❌ 数据库文件不存在: {db_path}")
        sys.exit(1)

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()

    # 检测数据库中的表，适配不同工具导出的格式
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
    tables = {row[0] for row in cursor.fetchall()}
    print(f"📋 检测到数据表: {', '.join(sorted(tables))}")

    # 读取联系人表
    contacts = {}
    contact_table = None
    for candidate in ["Contact", "contact", "Contacts", "contacts", "rcontact"]:
        if candidate in tables:
            contact_table = candidate
            break

    if contact_table:
        try:
            cursor.execute(f"SELECT * FROM {contact_table} LIMIT 1")
            cols = [desc[0] for desc in cursor.description]
            print(f"📇 联系人表 [{contact_table}] 字段: {', '.join(cols)}")

            # 适配不同字段名
            username_col = _find_column(cols, ["UserName", "username", "userName", "user_name"])
            nickname_col = _find_column(cols, ["NickName", "nickname", "nickName", "nick_name"])
            remark_col = _find_column(cols, ["Remark", "remark", "conRemark"])

            if username_col:
                query = f"SELECT {username_col}"
                if nickname_col:
                    query += f", {nickname_col}"
                if remark_col:
                    query += f", {remark_col}"
                query += f" FROM {contact_table}"

                cursor.execute(query)
                for row in cursor.fetchall():
                    username = row[0]
                    nickname = row[1] if nickname_col else ""
                    remark = row[2] if remark_col else ""
                    contacts[username] = {
                        "nickname": nickname or "",
                        "remark": remark or "",
                    }
                print(f"📇 已加载 {len(contacts)} 个联系人")
        except sqlite3.OperationalError as e:
            print(f"⚠️ 读取联系人表失败: {e}")

    # 读取消息表
    msg_table = None
    for candidate in ["MSG", "msg", "message", "Message", "Messages", "messages"]:
        if candidate in tables:
            msg_table = candidate
            break

    if not msg_table:
        print("❌ 未找到消息表，支持的表名: MSG, msg, message, Message")
        conn.close()
        sys.exit(1)

    cursor.execute(f"SELECT * FROM {msg_table} LIMIT 1")
    msg_cols = [desc[0] for desc in cursor.description]
    print(f"💬 消息表 [{msg_table}] 字段: {', '.join(msg_cols)}")

    # 适配字段名
    type_col = _find_column(msg_cols, ["Type", "type", "msg_type", "msgType"])
    content_col = _find_column(msg_cols, ["Content", "content", "msg_content", "StrContent"])
    time_col = _find_column(msg_cols, ["CreateTime", "createTime", "create_time", "timestamp"])
    sender_col = _find_column(msg_cols, ["IsSender", "isSender", "is_sender"])
    talker_col = _find_column(msg_cols, ["StrTalker", "strTalker", "str_talker", "talker", "UserName", "username"])

    if not all([content_col, time_col, talker_col]):
        print(f"❌ 缺少必要字段。需要: Content, CreateTime, StrTalker")
        print(f"   找到: content={content_col}, time={time_col}, talker={talker_col}")
        conn.close()
        sys.exit(1)

    # 构建查询 — 只取文本消息(1)和表情消息(47)
    select_cols = [talker_col, content_col, time_col]
    if sender_col:
        select_cols.append(sender_col)
    if type_col:
        select_cols.append(type_col)

    where_clause = ""
    if type_col:
        where_clause = f" WHERE {type_col} IN (1, 47)"

    query = f"SELECT {', '.join(select_cols)} FROM {msg_table}{where_clause} ORDER BY {time_col}"
    cursor.execute(query)

    # 按联系人分组
    messages_by_contact = {}
    total = 0
    for row in cursor.fetchall():
        talker = row[0]
        content = row[1] or ""
        timestamp = row[2]
        is_sender = row[3] if sender_col else 0
        msg_type = row[4] if type_col else 1

        # 过滤群聊消息（群聊的 talker 一般包含 @chatroom）
        if "@chatroom" in str(talker):
            continue

        # 过滤系统消息
        if str(talker).startswith("weixin") or str(talker).startswith("fmessage"):
            continue

        # 表情消息提取描述
        if msg_type == 47:
            content = parse_emoji_from_xml(content)

        # 跳过空消息
        if not content.strip():
            continue

        if talker not in messages_by_contact:
            messages_by_contact[talker] = []

        messages_by_contact[talker].append({
            "timestamp": int(timestamp),
            "is_sender": int(is_sender),
            "content": content.strip(),
            "msg_type": "text" if msg_type == 1 else "emoji",
        })
        total += 1

    conn.close()
    print(f"💬 共提取 {total} 条消息，涉及 {len(messages_by_contact)} 个联系人")

    # 保存数据
    return _save_messages(messages_by_contact, contacts, append)


def _find_column(columns: list, candidates: list) -> str | None:
    """从候选列名中找到匹配的列"""
    for c in candidates:
        if c in columns:
            return c
    return None


# ============================================================
# 格式 2: WeFlow 导出的 JSON
# ============================================================

def import_from_json(json_path: str, append: bool = False) -> dict:
    """
    从 WeFlow 导出的 JSON 文件导入

    预期格式（适配多种可能的 JSON 结构）：
    - 列表格式: [{sender, content, timestamp, ...}, ...]
    - 按联系人分组: {contact_id: {messages: [...], info: {...}}}
    """
    json_path = Path(json_path)
    if not json_path.exists():
        print(f"❌ JSON 文件不存在: {json_path}")
        sys.exit(1)

    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    messages_by_contact = {}
    contacts = {}

    if isinstance(data, list):
        # 消息列表格式
        for msg in data:
            talker = msg.get("talker") or msg.get("sender") or msg.get("contact") or msg.get("userName", "unknown")
            content = msg.get("content") or msg.get("message") or msg.get("text", "")
            timestamp = msg.get("timestamp") or msg.get("createTime") or msg.get("time", 0)
            is_sender = msg.get("isSender") or msg.get("is_sender") or msg.get("direction", 0)
            msg_type = msg.get("type") or msg.get("msgType", 1)

            # 只保留文本和表情
            if int(msg_type) not in (1, 47):
                continue

            if not content or not content.strip():
                continue

            if str(talker).endswith("@chatroom"):
                continue

            if talker not in messages_by_contact:
                messages_by_contact[talker] = []

            # 提取联系人信息
            if talker not in contacts:
                contacts[talker] = {
                    "nickname": msg.get("nickName") or msg.get("nickname", ""),
                    "remark": msg.get("remark", ""),
                }

            messages_by_contact[talker].append({
                "timestamp": int(timestamp),
                "is_sender": int(is_sender),
                "content": content.strip(),
                "msg_type": "text" if int(msg_type) == 1 else "emoji",
            })

    elif isinstance(data, dict):
        # 按联系人分组的格式
        for contact_id, contact_data in data.items():
            if isinstance(contact_data, dict):
                msgs = contact_data.get("messages") or contact_data.get("msgs", [])
                info = contact_data.get("info") or contact_data.get("contact", {})
                contacts[contact_id] = {
                    "nickname": info.get("nickName") or info.get("nickname", ""),
                    "remark": info.get("remark", ""),
                }
            elif isinstance(contact_data, list):
                msgs = contact_data
            else:
                continue

            for msg in msgs:
                content = msg.get("content") or msg.get("message") or msg.get("text", "")
                timestamp = msg.get("timestamp") or msg.get("createTime") or msg.get("time", 0)
                is_sender = msg.get("isSender") or msg.get("is_sender", 0)
                msg_type = msg.get("type") or msg.get("msgType", 1)

                if int(msg_type) not in (1, 47):
                    continue
                if not content or not content.strip():
                    continue

                if contact_id not in messages_by_contact:
                    messages_by_contact[contact_id] = []

                messages_by_contact[contact_id].append({
                    "timestamp": int(timestamp),
                    "is_sender": int(is_sender),
                    "content": content.strip(),
                    "msg_type": "text" if int(msg_type) == 1 else "emoji",
                })

    total = sum(len(msgs) for msgs in messages_by_contact.values())
    print(f"💬 共提取 {total} 条消息，涉及 {len(messages_by_contact)} 个联系人")

    return _save_messages(messages_by_contact, contacts, append)


# ============================================================
# 格式 3: WechatExporter 导出的 TXT
# ============================================================

def import_from_txt(txt_path: str, append: bool = False) -> dict:
    """
    从 WechatExporter 导出的 TXT 文件导入

    典型格式：
    ---
    2024-01-15 20:30:15 张三
    你好啊

    2024-01-15 20:30:20 我
    你好！
    ---
    """
    txt_path = Path(txt_path)
    if not txt_path.exists():
        print(f"❌ TXT 文件不存在: {txt_path}")
        sys.exit(1)

    # 从文件名推断联系人名
    contact_name = txt_path.stem
    contact_id = _slugify(contact_name)

    messages = []
    contacts = {contact_id: {"nickname": contact_name, "remark": ""}}

    # 解析消息格式：日期时间 + 发送者
    # 常见格式: "2024-01-15 20:30:15 张三" 或 "[2024-01-15 20:30:15] 张三:"
    msg_header_pattern = re.compile(
        r"[\[（]?(\d{4}[-/]\d{1,2}[-/]\d{1,2}\s+\d{1,2}:\d{2}(?::\d{2})?)[\]）]?\s+(.+?)[:：]?\s*$"
    )

    with open(txt_path, "r", encoding="utf-8") as f:
        lines = f.readlines()

    current_time = None
    current_sender = None
    current_content_lines = []

    def flush_message():
        """保存当前累积的消息"""
        if current_time and current_sender and current_content_lines:
            content = "\n".join(current_content_lines).strip()
            if content:
                # 判断是否是"我"发的
                is_sender = 1 if current_sender in ("我", "Me", "me") else 0
                try:
                    dt = datetime.strptime(current_time, "%Y-%m-%d %H:%M:%S")
                except ValueError:
                    try:
                        dt = datetime.strptime(current_time, "%Y-%m-%d %H:%M")
                    except ValueError:
                        dt = datetime.strptime(current_time.replace("/", "-"), "%Y-%m-%d %H:%M:%S")

                messages.append({
                    "timestamp": int(dt.timestamp()),
                    "is_sender": is_sender,
                    "content": content,
                    "msg_type": "text",
                })

    for line in lines:
        line = line.rstrip("\n")
        match = msg_header_pattern.match(line)
        if match:
            # 先保存之前的消息
            flush_message()
            current_time = match.group(1)
            current_sender = match.group(2).strip()
            current_content_lines = []
        elif line.strip() == "":
            continue
        else:
            if current_sender is not None:
                current_content_lines.append(line)

    # 保存最后一条
    flush_message()

    messages_by_contact = {contact_id: messages} if messages else {}
    print(f"💬 共提取 {len(messages)} 条消息")

    return _save_messages(messages_by_contact, contacts, append)


# ============================================================
# 通用函数
# ============================================================

def _slugify(name: str) -> str:
    """将联系人名转为文件系统安全的 slug"""
    # 移除特殊字符，保留中文、字母、数字
    slug = re.sub(r"[^\w\u4e00-\u9fff-]", "_", name)
    return slug.strip("_") or "unknown"


def _save_messages(messages_by_contact: dict, contacts: dict, append: bool = False) -> dict:
    """保存消息到文件系统，生成联系人索引"""
    ensure_data_dir()

    # 如果是追加模式，先加载已有数据
    existing_index = {}
    if append:
        index_path = DATA_DIR / "contacts_index.json"
        if index_path.exists():
            with open(index_path, "r", encoding="utf-8") as f:
                existing_list = json.load(f)
                existing_index = {c["contact_id"]: c for c in existing_list}
            print(f"📂 追加模式：已加载 {len(existing_index)} 个已有联系人")

    # 按联系人保存消息
    contact_index = []
    for contact_id, messages in messages_by_contact.items():
        if not messages:
            continue

        # 排序
        messages.sort(key=lambda m: m["timestamp"])

        # 联系人目录
        contact_dir = DATA_DIR / contact_id
        contact_dir.mkdir(exist_ok=True)

        # 追加模式：合并已有消息
        msg_file = contact_dir / "messages.jsonl"
        existing_msgs = []
        if append and msg_file.exists():
            existing_timestamps = set()
            with open(msg_file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        msg = json.loads(line)
                        existing_msgs.append(msg)
                        existing_timestamps.add(msg["timestamp"])

            # 只添加新消息（按时间戳去重）
            new_msgs = [m for m in messages if m["timestamp"] not in existing_timestamps]
            messages = existing_msgs + new_msgs
            messages.sort(key=lambda m: m["timestamp"])
            print(f"  📝 {contact_id}: 追加 {len(new_msgs)} 条新消息")

        # 写入 JSONL
        with open(msg_file, "w", encoding="utf-8") as f:
            for msg in messages:
                f.write(json.dumps(msg, ensure_ascii=False) + "\n")

        # 联系人信息
        info = contacts.get(contact_id, {})
        nickname = info.get("nickname", "")
        remark = info.get("remark", "")
        display_name = remark or nickname or contact_id

        # 统计只用对方发的消息
        their_msgs = [m for m in messages if not m["is_sender"]]

        entry = {
            "contact_id": contact_id,
            "nickname": nickname,
            "remark": remark,
            "display_name": display_name,
            "msg_count": len(messages),
            "their_msg_count": len(their_msgs),
            "first_msg_time": messages[0]["timestamp"],
            "last_msg_time": messages[-1]["timestamp"],
            "first_msg_date": datetime.fromtimestamp(messages[0]["timestamp"]).strftime("%Y-%m-%d"),
            "last_msg_date": datetime.fromtimestamp(messages[-1]["timestamp"]).strftime("%Y-%m-%d"),
        }
        contact_index.append(entry)

    # 合并已有索引（追加模式）
    if append and existing_index:
        for existing in existing_index.values():
            cid = existing["contact_id"]
            if cid not in messages_by_contact:
                contact_index.append(existing)

    # 按消息数降序排列
    contact_index.sort(key=lambda c: c["msg_count"], reverse=True)

    # 保存联系人索引
    index_path = DATA_DIR / "contacts_index.json"
    with open(index_path, "w", encoding="utf-8") as f:
        json.dump(contact_index, f, ensure_ascii=False, indent=2)

    print(f"\n✅ 导入完成！")
    print(f"   联系人数: {len(contact_index)}")
    print(f"   数据目录: {DATA_DIR}")
    print(f"   联系人索引: {index_path}")

    # 显示 Top 10
    print(f"\n📊 消息数 Top 10:")
    for i, c in enumerate(contact_index[:10], 1):
        print(f"   {i:2d}. {c['display_name']:<20s} {c['msg_count']:>6d} 条  ({c['first_msg_date']} ~ {c['last_msg_date']})")

    return {"contacts": contact_index, "data_dir": str(DATA_DIR)}


def detect_format(path: str) -> str:
    """自动检测文件格式"""
    path = Path(path)
    suffix = path.suffix.lower()

    if suffix in (".db", ".sqlite", ".sqlite3"):
        return "sqlite"
    elif suffix == ".json":
        return "json"
    elif suffix in (".txt", ".text"):
        return "txt"
    elif suffix == ".csv":
        return "json"  # CSV 当 JSON 处理
    else:
        # 尝试判断是否为 SQLite
        try:
            with open(path, "rb") as f:
                header = f.read(16)
            if header.startswith(b"SQLite format 3"):
                return "sqlite"
        except Exception:
            pass
        return "unknown"


def main():
    parser = argparse.ArgumentParser(
        description="微信聊天记录导入工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
支持的数据源格式:
  --db <path>     wechat-decrypt 解密后的 SQLite 数据库
  --json <path>   WeFlow 导出的 JSON 文件
  --txt <path>    WechatExporter 导出的 TXT 文件
  --auto <path>   自动检测格式

示例:
  python tools/import_chat.py --db ~/decrypted.db
  python tools/import_chat.py --json ~/weflow_export.json
  python tools/import_chat.py --auto ~/export_file --append
        """,
    )
    parser.add_argument("--db", help="SQLite 数据库路径")
    parser.add_argument("--json", help="JSON 文件路径")
    parser.add_argument("--txt", help="TXT 文件路径")
    parser.add_argument("--auto", help="自动检测格式的文件路径")
    parser.add_argument("--append", action="store_true", help="追加模式：保留已有数据，仅添加新消息")

    args = parser.parse_args()

    if args.db:
        import_from_sqlite(args.db, args.append)
    elif args.json:
        import_from_json(args.json, args.append)
    elif args.txt:
        import_from_txt(args.txt, args.append)
    elif args.auto:
        fmt = detect_format(args.auto)
        print(f"🔍 检测到格式: {fmt}")
        if fmt == "sqlite":
            import_from_sqlite(args.auto, args.append)
        elif fmt == "json":
            import_from_json(args.auto, args.append)
        elif fmt == "txt":
            import_from_txt(args.auto, args.append)
        else:
            print(f"❌ 无法识别文件格式: {args.auto}")
            print("   请使用 --db / --json / --txt 明确指定格式")
            sys.exit(1)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
