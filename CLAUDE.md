<!-- OPENSPEC:START -->
# OpenSpec Instructions

These instructions are for AI assistants working in this project.

Always open `@/openspec/AGENTS.md` when the request:
- Mentions planning or proposals
- Introduces new capabilities, breaking changes, architecture shifts
- Sounds ambiguous and you need the authoritative spec before coding

Use `@/openspec/AGENTS.md` to learn:
- How to create and apply change proposals
- Spec format and conventions
- Project structure and guidelines

<!-- OPENSPEC:END -->

## 项目规范

- **语言**：所有回答使用中文
- **代码注释**：中文
- **Commit message**：中文

## 技术栈

- Python 3.9+
- SQLite3（标准库）
- 可选：anthropic / openai SDK（LLM 分析）
- 无前端，纯 CLI 工具

## 核心原则

- **隐私第一**：所有处理在本地完成，PII 过滤必须在发送给 LLM 之前执行
- **渐进式**：无 API key 也能用（纯统计模式），有 API 体验更好
- **不碰解密**：本项目不做微信数据库解密，只处理已解密的数据
- **具体行为 > 抽象形容**：生成的 persona 写"他会说'好叭'"而不是"他很随和"
