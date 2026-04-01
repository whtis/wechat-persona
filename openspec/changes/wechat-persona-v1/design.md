## Context

目标是从微信聊天记录生成 AI 联系人 Agent。调研结论：

**数据导出**：
- 推荐 **WeFlow**（6k stars，macOS/Win/Linux，活跃维护，微信 4.0+）
- 备选 **wechat-decrypt**（2.3k stars，Python，提供 MCP Server）
- 备选 **WechatExporter**（7.8k stars，C++，iOS 备份导出）
- ⚠️ PyWxDump/chatlog 因微信律师函已删库

**Persona 生成**：
- 参考 **colleague-skill** 的五层 Persona 结构（Layer 0-5）
- 参考 **Chat-Haruhi-Suzumiya** 的 RAG + few-shot 方案
- 参考 **WeClone** 的数据预处理和隐私过滤
- MVP 阶段走 **Prompt Engineering** 路线（不做 fine-tune）

## Goals / Non-Goals

**Goals:**
- 解析微信解密后的 SQLite 数据库，提取联系人和消息
- 交互式选择联系人，预览消息统计
- 自动分析说话风格（统计 + LLM）
- 生成五层 Persona + 典型对话 few-shot examples
- 输出可直接使用的 OpenClaw Agent SKILL.md
- 支持追加数据和纠正

**Non-Goals:**
- 微信数据库解密（由第三方工具完成）
- Fine-tune 模型（MVP 走 prompt 路线）
- GUI 界面（CLI 工具）
- 群聊 Agent（仅支持 1v1 联系人）
- 自动部署到聊天平台

## Decisions

### 1. 技术路线：Prompt Engineering + RAG

MVP 不做 fine-tune，原因：
- 数据量要求低（500+ 条即可，fine-tune 需 2000+）
- 可以使用最强闭源模型（Claude Opus / GPT-4o）
- 迭代速度快（改 prompt 即刻生效）
- 无需 GPU

具体方案：
- **System Prompt**：五层 Persona 结构（参考 colleague-skill）
- **Few-shot Examples**：从聊天记录中精选 30-50 条典型对话
- **可选 RAG**：消息做 embedding，运行时检索相关对话动态拼接（Phase 2）

### 2. 数据库解析

微信 4.0+ 使用 SQLCipher 4 加密的 SQLite 数据库。解密后的数据库结构：

```sql
-- 消息表（核心）
MSG (
    localId INTEGER,           -- 消息 ID
    TalkerId INTEGER,          -- 联系人 ID
    Type INTEGER,              -- 消息类型 (1=文本, 3=图片, 34=语音, 43=视频, 47=表情, 49=链接...)
    Content TEXT,              -- 消息内容
    CreateTime INTEGER,        -- 时间戳
    IsSender INTEGER,          -- 0=对方发的, 1=我发的
    StrTalker TEXT,            -- 联系人微信号
    ...
)

-- 联系人表
Contact (
    UserName TEXT,
    NickName TEXT,
    Remark TEXT,               -- 备注名
    ...
)
```

不同工具导出格式略有差异，import_chat.py 需要兼容：
- WeFlow 导出的 JSON/CSV
- wechat-decrypt 解密的原始 SQLite
- WechatExporter 导出的 TXT/HTML

### 3. 风格分析：两阶段

**阶段一：统计分析**（Python，零 API 调用）
```python
style = {
    "avg_msg_length": 12.3,           # 平均消息长度
    "msg_length_distribution": {...},  # 短/中/长消息占比
    "top_words": ["哈哈", "好的", ...],  # 高频词 Top 20
    "catchphrases": ["绝了", "好叭"],    # 口头禅
    "emoji_freq": {"😂": 45, "👍": 30},  # 表情统计
    "punctuation_habits": {...},        # 标点习惯
    "reply_pattern": "short_burst",     # 一条长消息 vs 拆多条短消息
    "active_hours": [20, 21, 22, 23],   # 活跃时段
    "response_speed": "fast",           # 回复速度倾向
    "initiator_ratio": 0.35,           # 主动发起对话占比
}
```

**阶段二：LLM 分析**（可选，需 API）
- 投喂 200-500 条有代表性的消息给 Claude/GPT
- Prompt：参考 colleague-skill 的 `persona_analyzer.md`
- 输出：性格特征、说话习惯、口头禅、情绪模式的文字描述

### 4. Persona 五层结构（参考 colleague-skill）

```
Layer 0: 核心性格（具体行为规则，不是形容词）
         例："被问到不想回答的问题时会用'哈哈哈'岔开话题"
Layer 1: 身份背景
         例：性别、年龄段、职业、关系（朋友/同事/家人）
Layer 2: 表达风格
         口头禅列表 + 5 个场景下的真实回复示例
Layer 3: 对话模式
         回复速度偏好、消息长度偏好、表情使用习惯、话题偏好
Layer 4: 情感与关系
         和用户的关系定位、常聊话题、对不同话题的态度
Layer 5: 边界与纠正记录
         + 后续纠正追加在此
```

**关键原则**（同 colleague-skill）：
- 不写形容词（❌ "你很幽默"）
- 只写具体行为（✅ "别人说了尴尬的事会回复'绝了hhh'来化解"）
- 每层给真实对话示例

### 5. 典型对话精选算法

从全部消息中选 30-50 条"最有代表性"的对话片段：

1. **多样性**：覆盖不同话题（工作、生活、情感、搞笑）
2. **风格明显**：选口头禅、表情、特殊语气词出现频率高的片段
3. **对话完整**：保留上下文（我说了什么 → 对方怎么回）
4. **时间分散**：不全选同一天的

实现：按消息聚类（时间窗口分组），每组选风格得分最高的对话片段。

### 6. 隐私过滤

正则匹配移除：
- 手机号：`1[3-9]\d{9}`
- 身份证：`\d{17}[\dXx]`
- 银行卡：`\d{16,19}`
- 邮箱：`[\w.-]+@[\w.-]+`
- 地址：包含"区""路""号""楼""室"的详细地址
- 自定义屏蔽词

替换为占位符：`[手机号]`、`[身份证]`、`[银行卡]`、`[邮箱]`、`[地址]`

## Risk

- **微信数据库格式变化**：微信版本更新可能改变数据库结构。mitigation: import_chat.py 做多版本兼容，解析失败时报错提示。
- **消息数量不足**：某些联系人消息太少，生成的 persona 质量差。mitigation: 设最低门槛（建议 200+ 条），不足时警告并降级为简化模式。
- **LLM API 不可用**：没有 API key 时。mitigation: 纯统计模式也能产出基础 persona（质量较低但可用）。
- **隐私泄露**：PII 过滤不完整。mitigation: 过滤后让用户人工审核关键内容。
