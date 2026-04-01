## Why

我们想要一个工具，能从微信聊天记录中"蒸馏"出某个联系人的 AI 分身 —— 一个说话风格、语气习惯、表情偏好都和真人一致的 Agent。

参考 [colleague-skill](https://github.com/titanwings/colleague-skill) 的思路（从飞书/钉钉数据生成同事 AI），但数据源换成微信聊天记录，目标是生成可以在 OpenClaw/Claude Code 中直接使用的 Agent Skill。

## What Changes

新建 `wechat-persona` 项目，实现完整的数据链路：

1. **数据导入**：解析微信解密后的 SQLite 数据库（由 WeFlow 或 wechat-decrypt 导出）
2. **联系人选择**：交互式展示联系人列表（按消息数排序），支持搜索和筛选
3. **隐私过滤**：自动移除手机号、身份证、银行卡等 PII 信息
4. **风格分析**：统计 + LLM 双管齐下提取说话风格
5. **Persona 生成**：生成五层结构的 persona.md + 典型对话示例 + 最终 SKILL.md
6. **持续进化**：支持追加新数据和对话纠正

## Capabilities

### New Capabilities

- `chat-import`: 微信聊天记录导入工具。解析微信 4.0+ 解密后的 SQLite 数据库，提取消息、联系人、群聊信息。支持两种数据库格式：WeFlow 导出格式 和 wechat-decrypt 解密格式。
- `contact-selector`: 交互式联系人选择器。按消息数排序展示联系人，显示消息数、时间范围、最后聊天时间。支持关键词搜索。
- `privacy-filter`: PII 隐私过滤器。使用正则匹配移除手机号、身份证号、银行卡号、邮箱、地址等敏感信息。支持自定义屏蔽词列表。
- `style-analyzer`: 说话风格分析器。两阶段：(1) 统计分析 — 词频、句长分布、表情使用、回复模式；(2) LLM 分析 — 用 Claude/GPT 总结性格特征、说话习惯、口头禅。
- `persona-generator`: Agent Persona 生成器。参考 colleague-skill 的五层结构，从风格分析结果生成 persona.md，精选典型对话作为 few-shot examples，合成最终的 SKILL.md。
- `persona-evolution`: 持续进化机制。支持追加新聊天记录（增量 merge）和对话纠正（"他不会这样说"），维护版本历史。

## Impact

- **新增项目**：`~/workspace/wechat-persona/`
- **依赖**：Python 3.9+、sqlite3（标准库）、正则表达式（PII 过滤，无需第三方库）
- **可选依赖**：LLM API（Claude/GPT，用于风格分析和 persona 生成；无 API 也能用纯统计模式）
- **外部工具**：WeFlow（推荐）或 wechat-decrypt（用于导出微信聊天记录，本项目不包含解密功能）

## 数据流

```
微信桌面端 4.0+（运行中）
    │
    ▼  WeFlow / wechat-decrypt
解密后的 SQLite 数据库
    │
    ▼  import_chat.py
本地结构化数据（contacts.json + messages by contact）
    │
    ▼  select_contact.py
选定联系人的全部消息
    │
    ▼  privacy_filter.py
过滤后的消息（移除 PII）
    │
    ▼  analyze_style.py
风格分析报告（style.json）
    │
    ▼  gen_persona.py
contacts/{slug}/
├── SKILL.md        ← 可直接作为 OpenClaw Agent Skill
├── persona.md      ← 五层人格定义
├── style.json      ← 风格统计数据
├── examples.json   ← 精选典型对话
└── meta.json       ← 元数据
```

## 法律与隐私

⚠️ **重要提示**：
- 本项目 **不包含** 微信数据库解密功能，仅处理已解密的数据库
- 建议仅使用自己的聊天记录，或获得对方明确同意后使用
- 内置 PII 过滤器自动移除敏感信息
- 生成的 Agent 应标注 "AI 分身" 身份，不应用于冒充他人
- 微信官方对数据提取工具有法律追诉先例（PyWxDump/chatlog 因律师函删库），导出工具的使用风险由用户自行承担
