# Semi-EAP-MES-AI-FDE（Antigravity Edition v1.1）

> **实现版本**：`Antigravity Edition (v1.1.0-antigravity)` —— 严格遵循真实 **SEMI E37 (HSMS) + SEMI E5 (SECS-II)** 协议规范，融合中文 2-gram 混合检索、FastAPI `lifespan` 统一异常封装与全套 API 契约测试。  
> **半导体 EAP / MES 智能报文解析、过站追溯与 AI 异常初筛平台**  
> 面向半导体工业软件 FDE（Forward Deployed Engineer，前沿部署工程师）真实产线交付场景构建的生产级原型。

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

## 运行效果预览与 UI 优化前后对比

> **设计调性**：参考 **Palantir Foundry / ISA-101 工业控制室 HMI** 规范，从 v1.0 开发者 raw JSON 调试台迭代为面向一线产线工程师的深炭灰诊断控制台。
> - **视觉分层**：用深炭灰多层级表面替代纯黑/高亮刺眼配色，顶部常驻规则引擎在线状态与 `AI AUTO-CONTROL: LOCKED OFF` 安全锁标识；
> - **去 raw JSON 化**：将 HSMS 10 字节头拆解为 4 张结构化指标卡（指令、方向、Session/W-Bit、告警码），配合语法高亮的 SECS-II `<L[3]>` 递归消息树；
> - **语义色彩克制**：仅在 `CRITICAL` 告警和异常红线处使用警示红/琥珀色，提升产线高压排障时的第一眼信噪比。

| 优化前（v1.0 MVP 调试台） | 优化后（v2.0 工业控制室 HMI 风格） |
| :---: | :---: |
| ![Before v1.0](docs/screenshots/demo_v1_before.png) | ![After v2.0](docs/screenshots/demo.png) |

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

## 协作与交接文档（给 WorkBuddy / 协作者）
- [AGENTS.md](./AGENTS.md)：AI 编程助手交接规范、不可妥协的架构红线与代码约定
- [HANDOFF.md](./HANDOFF.md)：完整需求拆解、数据库/API 契约、分阶段开发任务清单与验收标准
- [GLOSSARY.md](./GLOSSARY.md)：半导体 EAP / MES 领域核心术语表
