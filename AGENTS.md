# AGENTS.md — AI 协作交接指南（适用于 WorkBuddy / Antigravity 等编程助手）

> **致接手的 AI 助手（WorkBuddy 等）**：请先通读本文件与 `HANDOFF.md`、`GLOSSARY.md`，严格遵守以下业务背景、工程红线与任务顺序，不要随意更改已定稿的目录结构和接口契约。

## 1. 项目背景与求职目标
- **开发者背景**：2027 届地理信息科学本科应届生，具备 SQL/Git 基础，Python 边做边学，目标岗位为 **半导体工业软件公司 FDE（前沿部署工程师，面向封测 / CIM 工业软件厂商）**。
- **项目核心价值**：直接命中半导体 FDE 岗位两大真实考察点：
  1. 技术一面：展示自己从 0 到 1 跑通的 EAP + MES + AI 工程闭环；
  2. 技术二面：**“给一段报文或一份产线数据，看你从哪下手”**。

## 2. 不可妥协的工程红线（Hard Guardrails）
1. **清楚哪些判断绝对不能交给 AI**：
   - 报文格式校验、字节长度检查、HSMS `T3/T6` 超时判定、MES 漏站/跳站校验、设备安全联锁 **必须 100% 由确定性 Python 规则代码完成**；
   - AI（LLM + RAG）只负责：原始日志摘要、历史故障案例检索、Top-3 根因排序与处置建议草稿；
   - 严禁设计“AI 自动下发设备控制指令”的功能。
2. **零 Docker 依赖可秒跑**：
   - 开发者本机暂未安装 Docker，存储层默认使用 **SQLite（含 FTS5）** + 本地轻量向量/混合检索（或本地嵌入式 Qdrant），确保 `uv run` 一条命令即可在 Windows 上完整运行。
3. **Provider 无关 + 离线 Mock 兜底**：
   - 所有大模型调用必须走 OpenAI 兼容 HTTP 接口，通过 `.env` 配置 `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL`；
   - 当 `LLM_API_KEY` 为空或 `USE_MOCK_LLM=true` 时，系统必须能通过内置确定性 Mock 跑通全部 API 与前端演示，方便无 Key 状态下做单元测试与演示。
4. **代码可读性优先**：
   - 开发者需要用这个项目应对面试深挖，代码必须结构清晰、带中文关键注释与 Python Type Hints，避免过度抽象或炫技框架。

## 3. 技术栈约定
- Python 3.11+（本机已安装 Python 3.13 + `uv`）
- 后端：`FastAPI` + `Pydantic v2` + `SQLite`
- 前端：零构建或极简静态 Web 页面（单文件 HTML + Tailwind CDN / 原生 JS，由 FastAPI 直接挂载 `/`，减少前端构建心智负担）
- 测试：`pytest`（每个核心模块必须配可运行单测）

## 4. 接手开发流程
1. 打开 `HANDOFF.md`，找到第一个未勾选 `[ ]` 的 Milestone。
2. 严格按 `HANDOFF.md` 中的数据表结构、API 契约和验收标准实现该 Milestone。
3. 每完成一个 Milestone，运行 `uv run pytest` 确保全部通过，并在 `HANDOFF.md` 中勾选 `[x]`，同时记录踩坑或变更说明。
