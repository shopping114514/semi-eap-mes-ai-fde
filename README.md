# Semi-EAP-MES-AI-FDE — WorkBuddy Edition

> **半导体 EAP / MES 智能报文解析、过站追溯与 AI 异常初筛平台**  
> 面向半导体工业软件 FDE（Forward Deployed Engineer，前沿部署工程师）真实产线交付场景构建的生产级原型。
>
> **版本标识：WorkBuddy Edition**（对应 `workbuddy-edition` 分支；与 `main` 分支的 **Antigravity Edition** 并行对照，用于比较不同 AI 协作实现）。FastAPI 标题与 Web 控制台右上角同样标注 `WorkBuddy Edition`。

## 为什么做这个项目？
在半导体封测与晶圆厂一线，**MES（生产执行）** 与 **EAP（设备自动化）** 往往存在三大痛点：
1. **设备方言难排查**：封装机、划片机、ATE 测试机通过 **SECS-II / HSMS** 协议通信，现场出问题时工程师需要从海量十六进制报文和日志中逐字节排查告警与通信超时（如 `T3/T6 Timeout`）。
2. **过站追溯链路长**：客户反馈单颗不良芯片（Die）或批次（Lot）异常时，跨表核查是否漏站/跳站、关联当时机台告警耗时极长。
3. **现场经验难沉淀**：同类异常在不同客户产线反复出现，缺乏“AI 初筛 + 人工确认 + 案例反哺”的工程闭环。

## 系统架构

```mermaid
flowchart LR
    A["模拟设备 / 原始 HSMS & SECS-II 日志"] --> B["EAP 报文解析器<br/>(确定性规则引擎)"]
    B --> C["MES 过站与追溯库<br/>(SQLite: 工单/批次/芯片/机台)"]
    B --> D["异常红线判定<br/>(漏站/超时/联锁 - 不交AI)"]
    B --> E["AI 异常初筛与根因推荐<br/>(RAG 历史故障案例库)"]
    C --> E
    E --> F["工程师人工确认 (HITL)"]
    F -->|"一键沉淀新规则/样例"| E
    F --> G["Web 交付控制台 (FastAPI + HTML/JS)"]
```

## 核心特性
- **EAP 协议仿真与拆包**：支持模拟与解析标准 HSMS/SECS-II 报文与日志（`S1F1/S1F2`、`S5F1` 告警、`S6F11` 事件上报、`T3/T6` 超时）。
- **MES 过站防呆与全链路反向追溯**：完整建模 `WorkOrder → Lot → Die → Equipment → TrackLog`，一键防漏站校验与不良芯片全链路反向追溯。
- **人机边界清晰的 AI 初筛**：确定性规则负责硬性红线校验，大模型 + 历史故障 RAG 负责日志摘要与 Top-3 根因推荐，严禁 AI 越权下发控机指令。
- **现场知识反哺闭环**：工程师确认一次根因后，一键将“报文特征 + 根因 + 处理 SOP”沉淀为可复用案例，下一个客户直接命中。

## 快速开始

```bash
# 1. 复制环境变量配置（支持任意 OpenAI 兼容 API，默认支持离线 Mock 跑通）
cp .env.example .env

# 2. 使用 uv 安装依赖
uv sync

# 3. 初始化模拟产线数据与历史故障案例库
uv run python scripts/seed_data.py

# 4. 启动 FastAPI 服务与 Web 控制台
uv run uvicorn app.main:app --reload --port 8001
```

## WorkBuddy Edition 实现要点
- **确定性 EAP 规则引擎**：真实 HSMS 10 字节头 + SECS-II Item 编解码（`ALCD/ALID/ALTX`、`CEID`），5 条确定性规则覆盖格式校验、字节长度截断、`T3/T6` 超时、`S5F1 Alarm Set`、事件语义；内置 5 个现场报文样例一键加载。
- **MES 过站防呆与反向追溯**：`DIE_ATTACH → WIRE_BOND → MOLDING → ATE_TEST → PACKING` 强顺序校验，返回缺失工序；按 `die_id` / `lot_id` 串联工单、批次、晶圆坐标、过站时间轴与同机台 ±5 分钟 EAP 告警。仿真数据故意埋入 2 条漏站 + 3 条告警关联异常。
- **人机边界清晰的 AI 初筛**：确定性红线、MES 事实与 AI 建议分层输出；SQLite FTS5 + 告警码加权 + 中文 bigram 混合检索；OpenAI 兼容接口 + 离线确定性 Mock 兜底；工程师人工确认后一键沉淀案例并立即生效。
- **零 Docker 开箱即跑**：SQLite（含 FTS5），`uv run uvicorn app.main:app --port 8001` 启动即自动初始化并灌入演示数据；单页 Web 控制台零构建、零 CDN 依赖，离线可完整演示。

## REST API 速览
| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/health` | 版本标识、Mock 模式与库表统计 |
| `GET` | `/api/eap/samples` | 5 个典型现场报文样例 |
| `POST` | `/api/eap/parse` | HSMS/SECS-II 报文或 EAP 文本日志确定性拆包 |
| `POST` | `/api/mes/track` | 过站提交，漏站/跳站返回 `409 SKIP_STEP` |
| `GET` | `/api/mes/trace/{die_id}` | 单颗芯片全链路反向追溯 |
| `GET` | `/api/mes/trace/lot/{lot_id}` | 批次级追溯汇总 |
| `POST` | `/api/ai/triage` | 确定性红线 + MES 上下文 + RAG + AI 建议 |
| `GET` / `POST` | `/api/knowledge/cases` | 案例库查询 / 人工确认后一键沉淀 |

## 一键验收
```bash
uv run python scripts/seed_data.py          # 幂等生成 data/semi_fde.db
uv run pytest                               # 全量单测（EAP / MES / AI / API 契约）
uv run uvicorn app.main:app --reload --port 8001
```

## 协作与交接文档（给 WorkBuddy / 协作者）
- [AGENTS.md](./AGENTS.md)：AI 编程助手交接规范、不可妥协的架构红线与代码约定
- [HANDOFF.md](./HANDOFF.md)：完整需求拆解、数据库/API 契约、分阶段开发任务清单与验收标准
- [GLOSSARY.md](./GLOSSARY.md)：半导体 EAP / MES 领域核心术语表
