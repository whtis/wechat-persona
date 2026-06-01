# WeChat Persona

把微信联系人"蒸馏"成 AI Agent —— 导出聊天记录，选择联系人，生成一个和他说话风格一模一样的 Agent。

## 工作流程

```
微信聊天记录导出 → 选择联系人 → 分析说话风格 → 生成 Persona Agent → 持续进化
```

## 快速开始

1. 用 WeFlow / wechat-decrypt 导出微信聊天记录（需要微信 4.0+ 桌面版在线）
2. 运行 `python tools/import_chat.py --db <解密后的数据库路径>` 导入数据
   - 支持的格式：`--db`（SQLite）、`--json`、`--txt`、`--csv`，或 `--auto` 自动识别
3. 运行 `python tools/select_contact.py` 选择联系人
4. 运行 `python tools/gen_persona.py --contact <联系人>` 生成 Agent

### CSV 列名约定（`--csv`）

列名大小写不敏感，支持中英文：

| 内部字段 | 接受的列名 |
|---------|-----------|
| 内容（必需） | `content` / `message` / `text` / `内容` / `Content` / `StrContent` |
| 时间（必需） | `timestamp` / `createTime` / `time` / `时间` / `CreateTime` |
| 联系人 | `talker` / `sender` / `contact` / `UserName` / `StrTalker` / `联系人` |
| 是否本人 | `is_sender` / `isSender` / `direction` / `方向`（值：1/0、true/false、我/对方）|
| 昵称 | `nickname` / `nickName` / `昵称` |
| 备注 | `remark` / `备注` |
| 消息类型 | `type` / `msgType` / `类型`（默认按文本处理）|

时间列同时接受 Unix 时间戳（秒或毫秒）和 `YYYY-MM-DD HH:MM:SS` 等常见格式。
如果 CSV 没有联系人列，文件名（去掉后缀）会被当作联系人 ID。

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
