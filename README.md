# WeChat Persona

把微信联系人"蒸馏"成 AI Agent —— 导出聊天记录，选择联系人，生成一个和他说话风格一模一样的 Agent。

## 工作流程

```
微信聊天记录导出 → 选择联系人 → 分析说话风格 → 生成 Persona Agent → 持续进化
```

## 快速开始

1. 用 WeFlow / wechat-decrypt 导出微信聊天记录（需要微信 4.0+ 桌面版在线）
2. 运行 `python tools/import_chat.py --db <解密后的数据库路径>`
3. 运行 `python tools/select_contact.py` 选择联系人
4. 运行 `python tools/gen_persona.py --contact <联系人>` 生成 Agent

## 隐私过滤

发送给 LLM 之前，`privacy_filter.py` 会自动把手机号、身份证、银行卡、邮箱、地址替换为占位符。

如果还想屏蔽真实姓名、公司代号等内置正则覆盖不到的内容，复制示例文件并按需修改：

```bash
cp blocked_words.example.txt blocked_words.txt
# 一行一个词；# 开头是注释
```

`blocked_words.txt` 已在 `.gitignore` 中忽略，不会被提交。命中后整词替换为 `[已屏蔽]`，统计写入 `data/<contact>/filter_stats.json`。

## 项目结构

```
wechat-persona/
├── openspec/                  # 提案和规范
├── tools/                     # Python 工具链
│   ├── import_chat.py         # 导入微信聊天记录
│   ├── select_contact.py      # 交互式选择联系人
│   ├── analyze_style.py       # 分析说话风格
│   ├── gen_persona.py         # 生成 persona agent
│   └── privacy_filter.py      # 隐私过滤
├── prompts/                   # Prompt 模板
│   ├── intake.md              # 基础信息录入
│   ├── style_analyzer.md      # 风格分析 prompt
│   ├── persona_builder.md     # 五层 persona 生成
│   └── persona_template.md    # 最终 Agent SKILL.md 模板
└── contacts/                  # 生成的联系人 Agent（按人名分目录）
    └── {slug}/
        ├── SKILL.md           # 完整 Agent Skill
        ├── persona.md         # 人格定义
        ├── style.json         # 风格统计数据
        ├── examples.json      # 典型对话示例
        └── meta.json          # 元数据
```
