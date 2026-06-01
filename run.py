#!/usr/bin/env python3
"""
一键执行完整流程

导入 → 选联系人 → 隐私过滤 → 风格分析 → 生成 Persona

用法:
  python run.py --db <数据库路径>              # 完整交互式流程
  python run.py --db <路径> --contact <id>     # 指定联系人，跳过选择
  python run.py --db <路径> --llm anthropic    # 启用 LLM 分析
"""

import argparse
import sys
from pathlib import Path

# 确保项目模块可导入
PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

from tools.import_chat import import_from_sqlite, import_from_json, import_from_txt, import_from_csv, detect_format
from tools.select_contact import select_contact_interactive, load_contacts_index, search_contacts
from tools.privacy_filter import filter_contact_messages
from tools.analyze_style import analyze
from tools.gen_persona import generate, collect_basic_info_interactive


def main():
    parser = argparse.ArgumentParser(
        description="WeChat Persona — 一键生成微信联系人 AI 分身",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python run.py --db ~/decrypted.db
  python run.py --json ~/weflow_export.json
  python run.py --db ~/decrypted.db --llm anthropic
  python run.py --db ~/decrypted.db --contact wxid_xxx --name 小王 --relationship 同事 -y
        """,
    )

    # 数据源
    source_group = parser.add_mutually_exclusive_group(required=True)
    source_group.add_argument("--db", help="SQLite 数据库路径")
    source_group.add_argument("--json", help="JSON 文件路径")
    source_group.add_argument("--txt", help="TXT 文件路径")
    source_group.add_argument("--csv", help="CSV 文件路径")
    source_group.add_argument("--auto", help="自动检测格式")
    source_group.add_argument("--skip-import", action="store_true",
                              help="跳过导入（使用已有数据）")

    # 联系人
    parser.add_argument("--contact", help="联系人 ID（跳过交互式选择）")
    parser.add_argument("--search", help="搜索联系人关键词")

    # LLM
    parser.add_argument("--llm", choices=["anthropic", "openai"],
                        help="LLM 提供商（默认不使用 LLM）")
    parser.add_argument("--no-llm", action="store_true",
                        help="禁用 LLM 分析")

    # Persona 基础信息
    parser.add_argument("--name", help="联系人称呼")
    parser.add_argument("--relationship", help="关系")

    # 其他
    parser.add_argument("--append", action="store_true", help="追加模式导入")
    parser.add_argument("--blocked-words", help="自定义屏蔽词文件")
    parser.add_argument("-y", "--yes", action="store_true", help="跳过所有确认")

    args = parser.parse_args()

    print("""
╔══════════════════════════════════════════════════════╗
║          WeChat Persona — 微信联系人 AI 分身          ║
║                                                      ║
║   导入聊天记录 → 分析说话风格 → 生成 Agent Skill      ║
╚══════════════════════════════════════════════════════╝
    """)

    # ============================================================
    # 步骤 1: 导入数据
    # ============================================================
    if not args.skip_import:
        print("=" * 50)
        print("  📥 步骤 1/5: 导入聊天记录")
        print("=" * 50)

        if args.db:
            import_from_sqlite(args.db, args.append)
        elif args.json:
            import_from_json(args.json, args.append)
        elif args.txt:
            import_from_txt(args.txt, args.append)
        elif args.csv:
            import_from_csv(args.csv, args.append)
        elif args.auto:
            fmt = detect_format(args.auto)
            if fmt == "sqlite":
                import_from_sqlite(args.auto, args.append)
            elif fmt == "json":
                import_from_json(args.auto, args.append)
            elif fmt == "txt":
                import_from_txt(args.auto, args.append)
            elif fmt == "csv":
                import_from_csv(args.auto, args.append)
            else:
                print(f"❌ 无法识别文件格式: {args.auto}")
                sys.exit(1)
    else:
        print("⏭️ 跳过导入，使用已有数据\n")

    # ============================================================
    # 步骤 2: 选择联系人
    # ============================================================
    print("\n" + "=" * 50)
    print("  👤 步骤 2/5: 选择联系人")
    print("=" * 50)

    contact_id = args.contact
    if not contact_id:
        if args.search:
            contacts = load_contacts_index()
            results = search_contacts(contacts, args.search)
            if not results:
                print(f"❌ 未找到包含 \"{args.search}\" 的联系人")
                sys.exit(1)
            if len(results) == 1:
                contact_id = results[0]["contact_id"]
                print(f"✅ 找到联系人: {results[0]['display_name']}")
            else:
                # 多个结果，进入交互选择
                selected = select_contact_interactive()
                contact_id = selected["contact_id"]
        else:
            selected = select_contact_interactive()
            contact_id = selected["contact_id"]

    print(f"\n✅ 已选择联系人: {contact_id}")

    # ============================================================
    # 步骤 3: 隐私过滤
    # ============================================================
    print("\n" + "=" * 50)
    print("  🔒 步骤 3/5: 隐私过滤")
    print("=" * 50)

    filter_contact_messages(contact_id, args.blocked_words)

    # ============================================================
    # 步骤 4: 风格分析
    # ============================================================
    print("\n" + "=" * 50)
    print("  📊 步骤 4/5: 风格分析")
    print("=" * 50)

    llm_provider = args.llm if not args.no_llm else None
    analyze(contact_id, llm_provider=llm_provider, no_llm=args.no_llm)

    # ============================================================
    # 步骤 5: 生成 Persona
    # ============================================================
    print("\n" + "=" * 50)
    print("  🎭 步骤 5/5: 生成 Persona")
    print("=" * 50)

    basic_info = None
    if args.name or args.yes:
        basic_info = {
            "name": args.name or contact_id,
            "relationship": args.relationship or "朋友",
        }

    output_dir = generate(
        contact_id,
        llm_provider=llm_provider,
        no_llm=args.no_llm,
        basic_info=basic_info,
        skip_confirm=args.yes,
    )

    # ============================================================
    # 完成
    # ============================================================
    print(f"""
{'='*50}
  🎉 全部完成！
{'='*50}

  Agent 输出目录: {output_dir}

  使用方式:
    1. 将 SKILL.md 复制到 Claude Code / OpenClaw 的 skills 目录
    2. 或直接把 SKILL.md 内容作为 System Prompt 使用

  后续操作:
    - 追加数据: python run.py --db <新数据库> --append --contact {contact_id}
    - 纠正行为: python tools/gen_persona.py --contact {contact_id} --correct "他不会这样说"
    - 重新分析: python tools/analyze_style.py --contact {contact_id} --merge
    """)


if __name__ == "__main__":
    main()
