## 1. 项目脚手架

- [ ] 1.1 初始化项目结构：tools/、prompts/、contacts/、openspec/
- [ ] 1.2 创建 requirements.txt（sqlite3 标准库、可选 openai/anthropic SDK）
- [ ] 1.3 创建 CLAUDE.md 项目规范
- [ ] 1.4 创建 .gitignore（忽略 contacts/ 下的聊天数据、API keys）

## 2. 数据导入（import_chat.py）

- [ ] 2.1 解析 wechat-decrypt 解密后的 SQLite 数据库
  - 读取 MSG 表：localId, TalkerId, Type, Content, CreateTime, IsSender, StrTalker
  - 读取 Contact 表：UserName, NickName, Remark
  - 只提取文本消息（Type=1）和表情消息（Type=47）
- [ ] 2.2 兼容 WeFlow 导出格式（JSON/CSV）
- [ ] 2.3 兼容 WechatExporter 导出格式（TXT）
- [ ] 2.4 生成联系人索引：contacts_index.json
  - 每个联系人：nickname, remark, msg_count, first_msg_time, last_msg_time
  - 按消息数降序排列
- [ ] 2.5 按联系人分目录存储消息：data/{contact_id}/messages.jsonl
  - 每行：{timestamp, is_sender, content, msg_type}

## 3. 联系人选择（select_contact.py）

- [ ] 3.1 读取 contacts_index.json，展示联系人列表
  - 显示：序号、备注名/昵称、消息数、最后聊天时间
  - 按消息数降序排列
- [ ] 3.2 支持关键词搜索（模糊匹配昵称/备注名）
- [ ] 3.3 选择后展示预览：消息数、时间范围、示例消息 5 条
- [ ] 3.4 确认选择，输出 contact_id 供后续工具使用

## 4. 隐私过滤（privacy_filter.py）

- [ ] 4.1 正则匹配过滤：手机号、身份证、银行卡、邮箱
- [ ] 4.2 地址模式匹配过滤
- [ ] 4.3 自定义屏蔽词列表（blocked_words.txt）
- [ ] 4.4 替换为占位符，记录过滤统计（过滤了多少条、哪些类型）
- [ ] 4.5 输出过滤后的消息文件

## 5. 风格分析（analyze_style.py）

- [ ] 5.1 统计分析（零 API 调用）
  - 平均消息长度 + 长度分布
  - 高频词 Top 30（去停用词）
  - 口头禅提取（在对方消息中高频但在通用语料中低频的词）
  - Emoji/表情包使用频率 Top 10
  - 标点习惯（感叹号/省略号/问号/无标点的比例）
  - 回复模式（一条长消息 vs 拆多条短消息）
  - 活跃时段分布
  - 主动发起 vs 被动回复比例
- [ ] 5.2 LLM 风格分析（可选，需 API key）
  - 抽样 300 条有代表性的消息
  - 使用 prompts/style_analyzer.md 模板
  - 输出：性格特征、说话习惯、情绪模式
- [ ] 5.3 合并输出 style.json + style_report.md（人可读的风格分析报告）

## 6. 典型对话精选

- [ ] 6.1 按时间窗口（5分钟间隔）将消息分组为对话片段
- [ ] 6.2 对每个片段打风格得分：
  - 包含口头禅 +2
  - 包含 emoji +1
  - 消息长度接近平均值 +1
  - 有完整一问一答 +2
- [ ] 6.3 按得分排序，选 Top 50，确保话题多样性
- [ ] 6.4 格式化为 few-shot 对话对：[User] → [联系人]
- [ ] 6.5 输出 examples.json

## 7. Prompt 模板

- [ ] 7.1 prompts/intake.md — 基础信息录入（姓名、关系、一句话描述）
- [ ] 7.2 prompts/style_analyzer.md — LLM 风格分析 prompt
- [ ] 7.3 prompts/persona_builder.md — 五层 Persona 生成 prompt
  - 输入：style.json + style_report.md + examples.json + 用户提供的基础信息
  - 输出：五层结构的 persona.md
  - 关键：每层必须给具体行为而非形容词
- [ ] 7.4 prompts/persona_template.md — 最终 SKILL.md 合成模板
  - 合并 persona.md + examples（作为 few-shot）+ 运行规则

## 8. Persona 生成（gen_persona.py）

- [ ] 8.1 主流程：读取 style.json + examples.json → 调用 LLM → 生成 persona.md
- [ ] 8.2 无 API 模式：从统计数据直接填充模板（质量较低但可用）
- [ ] 8.3 合成 SKILL.md：persona.md + few-shot examples + 运行规则
- [ ] 8.4 生成 meta.json：名称、创建时间、消息数、版本
- [ ] 8.5 输出到 contacts/{slug}/ 目录
- [ ] 8.6 生成后展示预览并让用户确认

## 9. 持续进化

- [ ] 9.1 追加数据：import_chat.py --append，增量导入新消息
- [ ] 9.2 重新分析：analyze_style.py --merge，合并新旧风格数据
- [ ] 9.3 对话纠正：gen_persona.py --correct "他不会这样说，他会说..."
  - 记录到 persona.md 的 Layer 5 Correction 节
- [ ] 9.4 版本管理：每次更新前自动备份到 contacts/{slug}/versions/

## 10. 一键流程

- [ ] 10.1 run.py — 一键执行完整流程（导入→选人→过滤→分析→生成）
  - `python run.py --db <数据库路径>`
  - 交互式引导，适合首次使用
- [ ] 10.2 SKILL.md — 作为 OpenClaw Skill 的入口文件，用户说"帮我生成一个微信联系人 Agent"时触发
- [ ] 10.3 更新 README.md 使用文档
