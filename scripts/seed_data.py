"""初始化仿真封测产线数据（幂等可重复执行）。

生成内容：
- 5 台封测设备、3 个工单、6 个批次、50 颗带晶圆坐标的芯片；
- 完整 5 步过站记录，其中故意埋入 2 条漏站异常 + 3 条设备告警关联异常；
- 与异常时间对齐的 EAP 告警/心跳/超时事件；
- 10 条历史半导体故障 SOP 案例（自动同步 FTS5 索引）。

用法：
    uv run python scripts/seed_data.py
    uv run python scripts/seed_data.py --reset   # 清空后重建
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

# 支持直接以 `uv run python scripts/seed_data.py` 运行
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.db import db_session, init_db

# 标准工艺路线与机台映射（与 app.mes.service 保持一致）
ROUTE = [
    ("DIE_ATTACH", 1, "DA-02"),
    ("WIRE_BOND", 2, "WB-01"),
    ("MOLDING", 3, "MD-01"),
    ("ATE_TEST", 4, "ATE-03"),
    ("PACKING", 5, "PK-01"),
]
EQP_TYPE_BY_STEP = {step: step for step, _, _ in ROUTE}
EQP_BY_STEP = {step: eqp for step, _, eqp in ROUTE}

BASE_TIME = datetime(2026, 12, 30, 8, 0, 0)

# 故意埋入的 2 条漏站异常：{die_id: 缺失工序}
SKIP_STEP_FIXTURES = {
    "DIE-2026-00017": "MOLDING",   # 跳过第 3 步塑封
    "DIE-2026-00042": "WIRE_BOND",  # 跳过第 2 步焊线
}

# 故意埋入的 3 条设备告警关联异常：{die_id: (工序, 告警码, ALCD, ALID, 告警文本, 结果)}
ALARM_FIXTURES = {
    "DIE-2026-00031": ("DIE_ATTACH", "DA-ALM-105", 81, 105, "Die Attach Vacuum Low", "FAIL"),
    "DIE-2026-00017": ("WIRE_BOND", "WB-ALM-101", 81, 101, "Wire Bond Ball Lift", "ALARM"),
    "DIE-2026-00042": ("ATE_TEST", "ATE-ALM-203", 81, 203, "Probe Card Contact Fail", "FAIL"),
}

EQUIPMENTS = [
    ("DA-02", "DIE_ATTACH", "OSAT-LINE-A", "RUNNING"),
    ("WB-01", "WIRE_BOND", "OSAT-LINE-A", "RUNNING"),
    ("MD-01", "MOLDING", "OSAT-LINE-A", "RUNNING"),
    ("ATE-03", "ATE_TEST", "OSAT-LINE-A", "ALARM"),
    ("PK-01", "PACKING", "OSAT-LINE-A", "RUNNING"),
]

WORK_ORDERS = [
    ("WO-2026-001", "NAND-X1", 500, "IN_PROGRESS"),
    ("WO-2026-002", "DRAM-D4", 300, "IN_PROGRESS"),
    ("WO-2026-003", "MCU-M8", 200, "COMPLETED"),
]

LOTS = [
    ("LOT-2026-001", "WO-2026-001", "ATE_TEST", "IN_PROGRESS"),
    ("LOT-2026-002", "WO-2026-001", "PACKING", "IN_PROGRESS"),
    ("LOT-2026-003", "WO-2026-001", "MOLDING", "IN_PROGRESS"),
    ("LOT-2026-004", "WO-2026-002", "WIRE_BOND", "IN_PROGRESS"),
    ("LOT-2026-005", "WO-2026-002", "ATE_TEST", "IN_PROGRESS"),
    ("LOT-2026-006", "WO-2026-003", "PACKING", "COMPLETED"),
]

# 10 条历史半导体封测故障 SOP 案例
FAULT_CASES = [
    (
        "ATE-ALM-203", "ATE_TEST",
        "ATE 测试机 S5F1 上报 ALID=203，Probe Card Contact Fail，测试位点接触电阻偏高导致批量误测。",
        "探针卡针尖污染或探针卡与晶圆/载板对位偏移，导致接触阻抗异常。",
        "1. 暂停该机台测试并隔离最近 1 个 Lot；2. 清洁探针卡针尖并检查针痕；3. 重新做针卡对位与接触电阻校验；4. 复测 3 颗抽检芯片确认恢复。",
        "王工（ATE 设备工程师）", "2026-09-12 10:20:00",
    ),
    (
        "WB-ALM-101", "WIRE_BOND",
        "焊线机 S5F1 上报 ALID=101，Wire Bond Ball Lift，焊点拉力测试不合格。",
        "劈刀端面磨损或焊接功率/压力参数漂移，导致金球与焊盘结合强度不足。",
        "1. 锁定最近 2 小时焊线批次；2. 检查劈刀寿命计数并更换劈刀；3. 校准超声功率与焊接压力；4. 做破坏性拉力测试确认合格。",
        "李工（WB 工艺工程师）", "2026-08-28 14:05:00",
    ),
    (
        "DA-ALM-105", "DIE_ATTACH",
        "固晶机 S5F1 上报 ALID=105，Die Attach Vacuum Low，取片时真空报警并伴随丢片。",
        "吸嘴密封圈老化或真空管路堵塞，导致取片负压建立失败。",
        "1. 停止自动取片并复位吸嘴；2. 清洁/更换吸嘴密封圈与滤芯；3. 检查真空表读数是否达到工艺下限；4. 空跑 5 次取放动作确认稳定。",
        "张工（DA 设备工程师）", "2026-08-15 09:42:00",
    ),
    (
        "COMM-T3-TIMEOUT", "HSMS",
        "EAP 日志出现 T3 Timeout waiting for S1F2，主机发送 S1F1 心跳后未收到机台回复。",
        "机台 EAP 进程卡死或 TCP 网络抖动，导致规定 T3 时间内未返回 replies。",
        "1. 检查机台侧 EAP 服务与 HSMS 会话状态；2. 排查交换机端口与网线链路；3. 确认机台未处于维护/停机模式；4. 恢复后先做 S1F1/S1F2 握手验证再恢复过站。",
        "陈工（EAP 系统工程师）", "2026-07-30 16:10:00",
    ),
    (
        "MD-ALM-301", "MOLDING",
        "塑封机 S5F1 上报 ALID=301，Mold Temperature Out of Spec，模温偏离工艺窗口。",
        "加热棒老化或热电偶漂移造成模温控制失稳，影响环氧塑封料流动性。",
        "1. 暂停投料并隔离当前模压批次；2. 用标准测温仪校验热电偶；3. 检查加热棒与温控 PID 参数；4. 空模稳定 15 分钟后复测模温曲线。",
        "赵工（Molding 工程师）", "2026-07-18 11:30:00",
    ),
    (
        "PK-ALM-402", "PACKING",
        "包装机 S5F1 上报 ALID=402，Sealing Leak Detected，封装气密性抽检失败。",
        "热封温度不足或封口模具残留异物，导致编带/托盘封口存在微漏。",
        "1. 隔离该班次已包装成品；2. 清洁热封模具并检查平整度；3. 校准热封温度与 dwell time；4. 按 AQL 抽样做氦检/染色渗透复验。",
        "刘工（包装质量工程师）", "2026-06-25 15:48:00",
    ),
    (
        "COMM-T6-TIMEOUT", "HSMS",
        "EAP 日志出现 T6 Timeout，数据帧传输超时，报文长度字段与实际字节数不一致。",
        "网络丢包或设备端组包异常导致 HSMS 帧截断，接收端等待剩余字节超时。",
        "1. 抓取原始十六进制帧核对 4 字节长度字段；2. 检查 TCP 重传与丢包率；3. 重启 HSMS 会话并重新建立连接；4. 校验完整帧的 Stream/Function 与 System Bytes。",
        "陈工（EAP 系统工程师）", "2026-06-11 13:22:00",
    ),
    (
        "ATE-ALM-209", "ATE_TEST",
        "ATE 测试机 S6F11 事件上报 CEID=209，测试向量比对失败（Functional Fail）。",
        "DUT 供电纹波过大或测试程序版本与产品型号不一致。",
        "1. 核对工单产品型号与测试程序版本；2. 用示波器检查 DUT 电源纹波；3. 复测不良芯片并确认失败 pin 分布；4. 必要时通知工艺工程师做失效分析。",
        "王工（ATE 设备工程师）", "2026-05-29 10:05:00",
    ),
    (
        "WB-ALM-108", "WIRE_BOND",
        "焊线机 S5F1 上报 ALID=108，Wire Loop Break，线弧断裂且断线位置集中在第 2 焊点。",
        "线弧张力参数偏大或劈刀楔面有毛刺，造成金线在抬线阶段被拉断。",
        "1. 检查断线形貌与焊点位置；2. 调整线弧高度与张力参数；3. 显微镜检查劈刀楔面并按需更换；4. 连续监控 100 次焊接循环。",
        "李工（WB 工艺工程师）", "2026-05-14 08:55:00",
    ),
    (
        "S6F11-CEID-501", "EAP",
        "设备上报 S6F11 事件但缺少 CEID=501 对应的 Lot 绑定信息，MES 无法关联批次。",
        "设备端事件报表配置缺失 Lot ID 变量，或换批时未同步下发工艺配方。",
        "1. 核对 S6F11 报文体中的 CEID 与变量列表；2. 在 EAP 事件映射表补齐 Lot ID 变量；3. 重新下发当前配方并确认机台回传 S6F12；4. 补录过站记录并做漏站校验。",
        "陈工（EAP 系统工程师）", "2026-04-20 17:15:00",
    ),
]


def _ts(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _insert_dies(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """生成 50 颗带晶圆坐标的芯片，均匀分布在 6 个批次。"""
    rows: list[tuple[str, str]] = []
    for index in range(1, 51):
        die_id = f"DIE-2026-{index:05d}"
        # 连续分段分配芯片到 6 个批次，便于现场按批次隔离与追溯
        lot_id = LOTS[min((index - 1) // 9, len(LOTS) - 1)][0]
        wafer_id = f"WAF-26-A{(index - 1) // 25 + 1:02d}"
        pos = (index - 1) % 25
        x_coord, y_coord = pos % 5 + 1, pos // 5 + 1
        grade = "A" if index % 7 else ("B" if index % 3 else "C")
        conn.execute(
            "INSERT INTO dies (die_id, lot_id, wafer_id, x_coord, y_coord, grade) VALUES (?, ?, ?, ?, ?, ?)",
            (die_id, lot_id, wafer_id, x_coord, y_coord, grade),
        )
        rows.append((die_id, lot_id))
    return rows


def _insert_track_and_events(conn: sqlite3.Connection, dies: list[tuple[str, str]]) -> None:
    """为每颗芯片生成 5 步过站记录，并埋入 2 条漏站 + 3 条告警关联异常。"""
    minute_cursor = 0
    alarm_events: list[tuple] = []

    for die_id, lot_id in dies:
        for step_name, step_seq, eqp_id in ROUTE:
            # 埋入漏站异常：跳过指定工序，不写 track_log
            if SKIP_STEP_FIXTURES.get(die_id) == step_name:
                continue

            stamp = BASE_TIME + timedelta(minutes=minute_cursor)
            minute_cursor += 1

            result = "PASS"
            if die_id in ALARM_FIXTURES and ALARM_FIXTURES[die_id][0] == step_name:
                _, alarm_code, alcd, alid, alarm_text, result = ALARM_FIXTURES[die_id]
                alarm_ts = stamp - timedelta(seconds=2)
                parsed = {
                    "sf_code": "S5F1",
                    "alarm_code": alarm_code,
                    "alcd": alcd,
                    "alid": alid,
                    "al_text": alarm_text,
                    "eqp_id": eqp_id,
                }
                alarm_events.append(
                    (
                        eqp_id, 5, 1, "EQP->EAP", "ALARM", alarm_code,
                        None, json.dumps(parsed, ensure_ascii=False), _ts(alarm_ts),
                    )
                )

            conn.execute(
                """INSERT INTO track_logs
                   (lot_id, die_id, eqp_id, step_name, step_seq, action, timestamp, result)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (lot_id, die_id, eqp_id, step_name, step_seq, "TRACK_OUT", _ts(stamp), result),
            )

    # 正常心跳与事件上报样本，丰富 EAP 事件表
    for eqp_id, _, _, _ in EQUIPMENTS:
        for stream, function, direction, status in [(1, 1, "EAP->EQP", "OK"), (6, 11, "EQP->EAP", "OK")]:
            conn.execute(
                """INSERT INTO eap_events
                   (eqp_id, stream, function, direction, status, alarm_code, raw_hex, parsed_json, timestamp)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    eqp_id, stream, function, direction, status, None, None,
                    json.dumps({"sf_code": f"S{stream}F{function}", "eqp_id": eqp_id}, ensure_ascii=False),
                    _ts(BASE_TIME + timedelta(minutes=stream * 7 + function)),
                ),
            )

    # 一条通信超时事件（S1F1 后未收到 S1F2 回复）
    timeout_parsed = {
        "sf_code": "S1F1", "timeout_type": "T3", "is_timeout": True,
        "rule_tags": ["T3_TIMEOUT"], "eqp_id": "WB-01",
    }
    alarm_events.append(
        (
            "WB-01", 1, 1, "EAP->EQP", "T3_TIMEOUT", "COMM-T3-TIMEOUT",
            None, json.dumps(timeout_parsed, ensure_ascii=False), _ts(BASE_TIME + timedelta(minutes=55)),
        )
    )

    conn.executemany(
        """INSERT INTO eap_events
           (eqp_id, stream, function, direction, status, alarm_code, raw_hex, parsed_json, timestamp)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        alarm_events,
    )


def seed(conn: sqlite3.Connection, reset: bool = False) -> dict[str, int]:
    """写入全部仿真数据；默认幂等（已有数据时跳过），reset=True 时覆盖重建。"""
    existing = conn.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0]
    if existing and not reset:
        return {"skipped": 1, "inserted": 0}

    if reset:
        # FTS5 通过触发器同步清理，避免残留索引
        for table in ("track_logs", "eap_events", "dies", "lots", "work_orders", "equipments", "fault_cases"):
            conn.execute(f"DELETE FROM {table}")

    conn.executemany(
        "INSERT INTO equipments (eqp_id, eqp_type, line_name, status) VALUES (?, ?, ?, ?)",
        EQUIPMENTS,
    )
    conn.executemany(
        "INSERT INTO work_orders (wo_id, product_code, target_qty, status) VALUES (?, ?, ?, ?)",
        WORK_ORDERS,
    )
    conn.executemany(
        "INSERT INTO lots (lot_id, wo_id, current_step, status) VALUES (?, ?, ?, ?)",
        LOTS,
    )
    dies = _insert_dies(conn)
    _insert_track_and_events(conn, dies)
    conn.executemany(
        """INSERT INTO fault_cases
           (alarm_code, eqp_type, symptom, root_cause, sop_steps, confirmed_by, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        FAULT_CASES,
    )

    counts = {
        table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in ("equipments", "work_orders", "lots", "dies", "track_logs", "eap_events", "fault_cases")
    }
    return {"skipped": 0, "inserted": 1, **counts}


def seed_if_empty(db_path: str | Path | None = None) -> dict[str, int]:
    """供 FastAPI 启动时调用：空库自动灌入演示数据。"""
    init_db(db_path)
    with db_session(db_path) as conn:
        return seed(conn, reset=False)


def main() -> None:
    parser = argparse.ArgumentParser(description="初始化 Semi-EAP-MES-AI-FDE 仿真封测产线数据")
    parser.add_argument("--reset", action="store_true", help="清空已有数据后重新生成")
    parser.add_argument("--db", type=str, default=None, help="指定 SQLite 数据库路径")
    args = parser.parse_args()

    path = init_db(args.db)
    with db_session(path) as conn:
        result = seed(conn, reset=args.reset)
    print(f"数据库: {path}")
    if result["skipped"]:
        print("仿真数据已存在，幂等跳过（如需重建请加 --reset）")
    else:
        print(
            "仿真数据生成完成："
            f"{result['work_orders']} 工单 / {result['lots']} 批次 / {result['dies']} 芯片 / "
            f"{result['equipments']} 设备 / {result['track_logs']} 过站记录 / "
            f"{result['eap_events']} EAP 事件 / {result['fault_cases']} 历史故障案例"
        )
        print(f"内置异常夹具：{len(SKIP_STEP_FIXTURES)} 条漏站 + {len(ALARM_FIXTURES)} 条告警关联异常")


if __name__ == "__main__":
    main()
