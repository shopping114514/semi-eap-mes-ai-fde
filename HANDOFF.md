# HANDOFF.md — 详细需求规格与分阶段开发清单

本文档作为 **项目 A（Semi-EAP-MES-AI-FDE）** 的权威交接蓝图，供 WorkBuddy 或其他协作者无缝接手开发。

---

## 一、目标目录结构

```text
semi-eap-mes-ai-fde/
├── README.md
├── AGENTS.md
├── HANDOFF.md
├── GLOSSARY.md
├── pyproject.toml
├── .env.example
├── .gitignore
├── app/
│   ├── main.py                 # FastAPI 入口 & 挂载静态 Web 控制台
│   ├── config.py               # 读取 .env（LLM_BASE_URL / API_KEY / USE_MOCK_LLM）
│   ├── db.py                   # SQLite 初始化、表结构与 FTS5 索引
│   ├── eap/
│   │   ├── parser.py           # HSMS / SECS-II 报文与日志解析器（确定性规则）
│   │   └── simulator.py        # 生成模拟设备报文与典型异常日志
│   ├── mes/
│   │   ├── models.py           # Pydantic 模型：WorkOrder / Lot / Die / TrackEvent
│   │   └── service.py          # 过站防漏站校验、反向全链路追溯服务
│   ├── ai/
│   │   ├── llm_client.py       # OpenAI 兼容客户端 + 离线 Mock 兜底
│   │   ├── knowledge.py        # 历史故障案例库检索（FTS5 + 规则打分/向量）与一键沉淀
│   │   └── triage.py           # 异常初筛编排：规则红线 + MES 上下文 + AI 根因推荐
│   └── static/
│       └── index.html          # 单页 Web 控制台（报文拆包 / 芯片追溯 / AI 初筛 / 案例沉淀）
├── scripts/
│   └── seed_data.py            # 初始化仿真封测产线数据（工单/批次/芯片/机台/故障案例）
└── tests/
    ├── test_eap_parser.py
    ├── test_mes_trace.py
    └── test_ai_triage.py
```

---

## 二、核心数据契约

### 1. SQLite 核心表结构
- `equipments(eqp_id TEXT PRIMARY KEY, eqp_type TEXT, line_name TEXT, status TEXT)`
  - 示例：`WB-01`（焊线机 Wire Bonder）、`DA-02`（固晶机 Die Attach）、`ATE-03`（测试机）
- `work_orders(wo_id TEXT PRIMARY KEY, product_code TEXT, target_qty INT, status TEXT)`
- `lots(lot_id TEXT PRIMARY KEY, wo_id TEXT, current_step TEXT, status TEXT)`
- `dies(die_id TEXT PRIMARY KEY, lot_id TEXT, wafer_id TEXT, x_coord INT, y_coord INT, grade TEXT)`
- `track_logs(id INTEGER PRIMARY KEY AUTOINCREMENT, lot_id TEXT, die_id TEXT, eqp_id TEXT, step_name TEXT, step_seq INT, action TEXT, timestamp TEXT, result TEXT)`
- `eap_events(id INTEGER PRIMARY KEY AUTOINCREMENT, eqp_id TEXT, stream INT, function INT, direction TEXT, status TEXT, alarm_code TEXT, raw_hex TEXT, parsed_json TEXT, timestamp TEXT)`
- `fault_cases(id INTEGER PRIMARY KEY AUTOINCREMENT, alarm_code TEXT, eqp_type TEXT, symptom TEXT, root_cause TEXT, sop_steps TEXT, confirmed_by TEXT, created_at TEXT)` + 对应 `fault_cases_fts`（FTS5 全文检索表）

### 2. 核心 REST API 契约
- `POST /api/eap/parse`：输入原始 HSMS 十六进制报文或 EAP 文本日志，返回结构化解析结果（Stream/Function、指令含义、是否超时、告警码、确定性规则判定标签）。
- `POST /api/mes/track`：提交过站请求，执行**防漏站/跳站确定性校验**（如未过第 2 步直接过第 3 步必须拦截报错）。
- `GET /api/mes/trace/{die_id}`：输入芯片号（如 `DIE-2026-00042`），返回完整反向追溯链路（所属工单/批次、经过的全部工序与机台、期间该机台产生的 EAP 告警事件）。
- `POST /api/ai/triage`：输入原始告警日志 + 可选 `die_id`/`eqp_id`，执行：
  1. 确定性解析与规则红线校验；
  2. 关联 MES 过站上下文；
  3. 检索历史故障案例库（RAG）；
  4. 调用 LLM（或 Mock）输出：摘要、Top-3 根因及置信度、历史案例出处、建议人工核查步骤（明确标注“严禁自动控机”）。
- `POST /api/knowledge/cases`：工程师人工确认根因后，一键将新案例写入 `fault_cases` 与 FTS5 索引，立即生效供后续检索。

---

## 三、分阶段开发任务清单（WorkBuddy 按顺序勾选推进）

### Milestone 1：工程骨架与仿真数据底座
- [x] 完成 `app/config.py`、`app/db.py` 与 SQLite 建表脚本
- [x] 完成 `scripts/seed_data.py`：生成 3 个工单、6 个批次、50 颗带晶圆坐标的芯片、5 台封测设备、完整过站记录（其中故意埋入 2 条漏站异常 + 3 条设备告警关联异常）以及 10 条历史半导体故障 SOP 案例
- [x] **验收标准**：运行 `uv run python scripts/seed_data.py` 成功生成 `data/semi_fde.db` 且幂等可重复执行

### Milestone 2：EAP（SECS-II / HSMS）报文解析器与模拟器
- [x] 实现 `app/eap/parser.py`：
  - 支持解析 HSMS 10 字节报文头（Session ID、Header Byte 2/3 解析 Stream & Function、PType/SType、System Bytes）
  - 支持解析文本格式 EAP 日志（提取时间戳、机台号、S/F 码、`ALCD/ALID` 告警码、`T3/T6 Timeout`）
  - 确定性规则引擎：自动识别 `T3 Timeout`、`S5F1 Alarm Set`、报文长度截断异常
- [x] 实现 `app/eap/simulator.py`：提供 5 个典型现场报文样例（正常心跳 `S1F1`、测试机告警 `S5F1`、事件上报 `S6F11`、通信超时 `T3`、畸形截断报文）
- [x] 编写 `tests/test_eap_parser.py`
- [x] **验收标准**：`uv run pytest tests/test_eap_parser.py` 全部通过

### Milestone 3：MES 过站防呆与全链路反向追溯
- [x] 实现 `app/mes/service.py`：
  - 标准工艺路线顺序校验（`DIE_ATTACH(1) -> WIRE_BOND(2) -> MOLDING(3) -> ATE_TEST(4) -> PACKING(5)`），跳站/漏站必须拦截并返回缺失工序
  - 按 `die_id` 或 `lot_id` 一键反向追溯（串联 `work_orders`、`lots`、`dies`、`track_logs`、`eap_events`）
- [x] 编写 `tests/test_mes_trace.py`
- [x] **验收标准**：`uv run pytest tests/test_mes_trace.py` 全部通过，漏站拦截准确率 100%

### Milestone 4：AI 异常初筛、历史案例 RAG 与知识反哺闭环
- [x] 实现 `app/ai/llm_client.py`（OpenAI 兼容接口 + `USE_MOCK_LLM` 离线兜底）
- [x] 实现 `app/ai/knowledge.py`（SQLite FTS5 混合关键词/告警码精准检索 + 新增案例一键入库）
- [x] 实现 `app/ai/triage.py`（串联 EAP 确定性判定 + MES 上下文 + RAG 案例 + LLM 输出结构化 JSON 建议）
- [x] 编写 `tests/test_ai_triage.py`（验证新增一条案例后，下一次同类报文初筛能立刻命中该案例）
- [x] **验收标准**：`uv run pytest` 全套通过

### Milestone 5：FastAPI 接口与单页 Web 交付控制台
- [x] 完成 `app/main.py` 全部 REST API 与异常统一封装
- [x] 完成 `app/static/index.html`：包含 4 个标签页（① EAP 报文一键加载与拆包；② MES 芯片反向追溯时间轴；③ AI 异常初筛与人工确认沉淀；④ 历史案例库查看）
- [x] **验收标准**：浏览器打开 `http://127.0.0.1:8001` 可完整演示“粘贴报文 → 拆包 → 追溯 → AI 初筛 → 一键沉淀案例”全流程

---

## 四、WorkBuddy Edition 实施记录与变更说明
- **分支与版本**：全部实现位于 `workbuddy-edition` 分支，README 标题、FastAPI `title` 与 Web 控制台右上角均标注 **WorkBuddy Edition**（与 `main` 分支 Antigravity Edition 对照）。
- **工程红线落实**：报文格式/长度、`T3/T6` 超时、MES 漏站/跳站、设备类型与停机联锁全部由确定性 Python 规则完成；LLM/Mock 仅输出摘要、Top-3 根因与人工核查草稿，输出中固定携带「严禁自动控机」策略且 `ai_allowed_to_control_equipment=False`。
- **关键实现补充**：
  - HSMS 帧按真实 4 字节长度头 + 10 字节头解析，SECS-II 消息体实现标准 Item 编解码（U1/U2/A/L），`S5F1` 提取 `ALCD/ALID/ALTX`，`S6F11` 提取 `CEID`；长度字段与实际字节数不符或 SECS-II 体越界均标 `TRUNCATED_FRAME`。
  - 历史案例检索采用「FTS5 MATCH + 告警码精确加权 + 中文 2 字 bigram 子串」混合方案，解决 FTS5 `unicode61` 对中文连续词组不分词的问题；FTS5 外部内容表通过触发器与 `fault_cases` 实时同步，新增案例即刻生效。
  - `pyproject.toml` 补充 `[tool.pytest.ini_options] pythonpath = ["."]` 解决 pytest 找不到 `app` 模块；`scripts/seed_data.py` 自举项目根路径以支持 `uv run python scripts/seed_data.py` 直接运行。
  - 新增 `tests/test_api_contract.py` 覆盖 REST 契约与 Web 页面版本标注（不改动已定稿的核心目录与接口契约）。
  - 仿真数据按连续 9 颗芯片分段分配批次，异常夹具分布于 `DIE-2026-00017`（漏 MOLDING + WB 告警）、`DIE-2026-00042`（漏 WIRE_BOND + ATE 告警）与 `DIE-2026-00031`（DA 告警）。
- **验收结果**：`uv run python scripts/seed_data.py` 幂等生成 `data/semi_fde.db`（3 工单 / 6 批次 / 50 芯片 / 5 设备 / 248 过站记录 / 14 EAP 事件 / 10 案例）；`uv run pytest` 共 29 项全部通过。
