"""
幂等初始化仿真半导体封测产线数据库：
- 5 台核心设备（DA-02 固晶机、WB-01 焊线机、MOLD-01 塑封机、ATE-03 测试机、PACK-01 编带包装机）
- 3 个工单、6 个批次、50 颗带晶圆 (X, Y) 坐标的芯片
- 完整过站日志（故意埋入 1 个历史跳站异常批次 LOT-2026-B02 与 3 条设备告警关联事件）
- 10 条真实风格历史半导体故障 SOP 案例
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db import get_connection, init_db
from app.eap.parser import parse_eap_input
from app.eap.simulator import SAMPLE_MESSAGES


def seed_all(db_path: Path | None = None) -> None:
    target = init_db(db_path)
    conn = get_connection(target)
    try:
        # 清空旧数据保证幂等重跑
        for table in ["track_logs", "eap_events", "dies", "lots", "work_orders", "equipments", "fault_cases"]:
            conn.execute(f"DELETE FROM {table}")
        conn.execute("DELETE FROM fault_cases_fts")

        # 1. 机台
        equipments = [
            ("DA-02", "DIE_ATTACH", "LINE-A", "RUNNING"),
            ("WB-01", "WIRE_BONDER", "LINE-A", "ALARM"),
            ("MOLD-01", "MOLDING", "LINE-A", "RUNNING"),
            ("ATE-03", "ATE_TESTER", "LINE-A", "TIMEOUT"),
            ("PACK-01", "PACKING", "LINE-A", "IDLE"),
        ]
        conn.executemany("INSERT INTO equipments VALUES (?, ?, ?, ?)", equipments)

        # 2. 工单
        work_orders = [
            ("WO-2026-001", "QFN-48-MCU-V2", 2000, "RUNNING"),
            ("WO-2026-002", "BGA-144-SOC-PRO", 1500, "RUNNING"),
            ("WO-2026-003", "SOP-16-PMIC-G3", 5000, "DONE"),
        ]
        conn.executemany("INSERT INTO work_orders VALUES (?, ?, ?, ?)", work_orders)

        # 3. 批次
        lots = [
            ("LOT-2026-A01", "WO-2026-001", "ATE_TEST", "HOLD"),
            ("LOT-2026-A02", "WO-2026-001", "WIRE_BOND", "RUNNING"),
            ("LOT-2026-B01", "WO-2026-002", "ATE_TEST", "RUNNING"),
            ("LOT-2026-B02", "WO-2026-002", "MOLDING", "HOLD"),  # 埋入跳站异常（跳过 WIRE_BOND）
            ("LOT-2026-C01", "WO-2026-003", "PACKING", "DONE"),
            ("LOT-2026-C02", "WO-2026-003", "DIE_ATTACH", "RUNNING"),
        ]
        conn.executemany("INSERT INTO lots VALUES (?, ?, ?, ?)", lots)

        # 4. 50 颗芯片（带 Wafer 坐标）
        dies = []
        lot_ids = [l[0] for l in lots]
        for idx in range(1, 51):
            die_id = f"DIE-2026-{idx:05d}"
            lot_id = lot_ids[(idx - 1) % len(lot_ids)]
            wafer_id = f"WAFER-{(idx - 1) // 20 + 1:03d}"
            x_coord = (idx * 3) % 20
            y_coord = (idx * 5) % 20
            grade = "NG" if idx in {8, 12, 25, 34} else "PASS"
            dies.append((die_id, lot_id, wafer_id, x_coord, y_coord, grade))
        # 确保演示芯片 DIE-2026-00012 在 LOT-2026-A01，DIE-2026-00025 在 LOT-2026-B02（含漏站）
        dies[11] = ("DIE-2026-00012", "LOT-2026-A01", "WAFER-001", 14, 11, "NG")
        dies[24] = ("DIE-2026-00025", "LOT-2026-B02", "WAFER-002", 18, 2, "NG")
        dies[7] = ("DIE-2026-00008", "LOT-2026-A02", "WAFER-001", 9, 7, "NG")
        conn.executemany("INSERT INTO dies VALUES (?, ?, ?, ?, ?, ?)", dies)

        # 5. 过站记录
        track_logs = [
            # LOT-2026-A01 完整经过 1->2->3->4，并在 WB-01 / ATE-03 期间关联告警
            ("LOT-2026-A01", None, "DA-02", "DIE_ATTACH", 1, "TRACK_OUT", "2026-12-30 08:10:00", "PASS"),
            ("LOT-2026-A01", None, "WB-01", "WIRE_BOND", 2, "TRACK_OUT", "2026-12-30 09:40:00", "PASS"),
            ("LOT-2026-A01", None, "MOLD-01", "MOLDING", 3, "TRACK_OUT", "2026-12-30 11:15:00", "PASS"),
            ("LOT-2026-A01", "DIE-2026-00012", "ATE-03", "ATE_TEST", 4, "TRACK_OUT", "2026-12-30 14:25:00", "FAIL"),
            # LOT-2026-A02 正常走到第 1 步
            ("LOT-2026-A02", None, "DA-02", "DIE_ATTACH", 1, "TRACK_OUT", "2026-12-30 10:06:00", "HOLD"),
            # LOT-2026-B02 故意缺少 step_seq=2 (WIRE_BOND)，用于演示反向追溯揪出历史漏站
            ("LOT-2026-B02", None, "DA-02", "DIE_ATTACH", 1, "TRACK_OUT", "2026-12-30 09:00:00", "PASS"),
            ("LOT-2026-B02", None, "MOLD-01", "MOLDING", 3, "TRACK_OUT", "2026-12-30 13:10:00", "HOLD"),
            # LOT-2026-C01 全流程完成
            ("LOT-2026-C01", None, "DA-02", "DIE_ATTACH", 1, "TRACK_OUT", "2026-12-29 08:00:00", "PASS"),
            ("LOT-2026-C01", None, "WB-01", "WIRE_BOND", 2, "TRACK_OUT", "2026-12-29 09:30:00", "PASS"),
            ("LOT-2026-C01", None, "MOLD-01", "MOLDING", 3, "TRACK_OUT", "2026-12-29 11:00:00", "PASS"),
            ("LOT-2026-C01", None, "ATE-03", "ATE_TEST", 4, "TRACK_OUT", "2026-12-29 13:00:00", "PASS"),
            ("LOT-2026-C01", None, "PACK-01", "PACKING", 5, "TRACK_OUT", "2026-12-29 15:00:00", "PASS"),
        ]
        conn.executemany(
            "INSERT INTO track_logs (lot_id, die_id, eqp_id, step_name, step_seq, action, timestamp, result) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            track_logs,
        )

        # 6. 写入样例 EAP 告警事件
        for sample in SAMPLE_MESSAGES[:3]:
            parsed = parse_eap_input(sample["payload"], eqp_id=sample["eqp_id"])
            conn.execute(
                """
                INSERT INTO eap_events (eqp_id, stream, function, direction, status, alarm_code, raw_hex, parsed_json, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    parsed.eqp_id or sample["eqp_id"],
                    parsed.stream or 0,
                    parsed.function or 0,
                    parsed.direction,
                    parsed.severity,
                    parsed.alarm_code,
                    sample["payload"] if parsed.input_mode == "hsms_hex" else None,
                    json.dumps(parsed.model_dump(), ensure_ascii=False),
                    parsed.timestamp or "2026-12-30 14:20:00",
                ),
            )

        # 7. 10 条半导体历史故障 SOP 案例
        fault_cases = [
            (
                "ALM_WB_5004",
                "WIRE_BONDER",
                "焊线机上报 S5F1 超声键合压力/能量漂移超限 (Ultrasonic Bond Force Drift)",
                "劈刀(Capillary)寿命接近上限或超声换能器阻抗偏移导致键合拉力波动",
                "1. 核查劈刀累计打线次数是否超 800K；2. 更换劈刀并重新校准 Bond Force；3. 执行首件金球推力/拉力测试通过后由工艺工程师人工放行。",
                "Senior-FDE-Lin",
                "2026-11-12 10:00:00",
            ),
            (
                "ERR_T3_4500",
                "ATE_TESTER",
                "主机下发 S2F41 PP_SELECT 后等待 S2F42 发生 T3 Timeout (45s)",
                "测试机工控机 SECS 通信守护进程挂起，或测试程序(Test Program)加载阻塞导致未及时回包",
                "1. 在 EAP 服务器 ping 机台 IP 并确认 HSMS 端口(默认5000)连接状态；2. 现场核查 ATE 是否切回 Local 模式；3. 排查测试程序路径权限后重连。",
                "Senior-FDE-Chen",
                "2026-11-18 16:30:00",
            ),
            (
                "ALM_DA_2011",
                "DIE_ATTACH",
                "固晶机吸嘴真空度低于 -60kPa 触发安全联锁停机 (Collet Vacuum Low)",
                "真空吸嘴微孔被银胶残渣堵塞或气路电磁阀漏气，易造成芯片吸偏或碎裂",
                "1. 保持设备 Hold 状态严禁强行复机；2. 拆卸并用超声波清洗吸嘴；3. 校验真空表负压恢复至 -75kPa 以下并复检本批次首 5 颗芯片。",
                "Senior-FDE-Wang",
                "2026-11-25 09:15:00",
            ),
            (
                "ALM_MOLD_3102",
                "MOLDING",
                "塑封机模具温度温差超过 ±3°C 触发工艺告警",
                "下模加热棒局部老化或热电偶接触不良导致模腔固化不均",
                "1. 导出温控曲线比对各分区设定值；2. 测量加热棒阻值与热电偶接插件；3. 隔离该模次产品进行 X-Ray 气泡抽检。",
                "Senior-FDE-Lin",
                "2026-12-01 11:20:00",
            ),
            (
                "ALM_ATE_6201",
                "ATE_TESTER",
                "ATE 连续 5 颗芯片触发 Open/Short 开短路测试失败并自动停机",
                "测试座(Socket)探针积碳或针脚弯曲导致接触阻抗过高",
                "1. 使用清针片清洁 Socket 探针；2. 显微镜核查针脚共面度；3. 使用 Golden Sample 验证通过后再恢复量产。",
                "Senior-FDE-Chen",
                "2026-12-04 14:40:00",
            ),
            (
                "ERR_T6_5100",
                "ALL",
                "HSMS Select.req / Linktest.req 发生 T6 控制事务超时",
                "产线交换机 VLAN 策略变更或机台防火墙拦截 5000 端口",
                "1. 使用抓包工具确认 TCP 三次握手是否成功；2. 联系厂务 IT 核查产线白名单与端口映射；3. 恢复后执行 S1F13 重建通信。",
                "Senior-FDE-Zhang",
                "2026-12-07 19:00:00",
            ),
            (
                "ALM_WB_5019",
                "WIRE_BONDER",
                "金线断线检测 (EFO / Wire Break) 频繁触发 S5F1",
                "线夹张力过大或 EFO 打火电极间距偏移导致焊球成形不良",
                "1. 检查线夹气缸气压与金线走线路径；2. 校准 EFO 电极间距与放电电流；3. 抽检 10 颗确认弧高与球径符合规格。",
                "Senior-FDE-Wang",
                "2026-12-10 08:50:00",
            ),
            (
                "ALM_DA_2045",
                "DIE_ATTACH",
                "视觉对位系统 (PR Vision) 识别晶圆定位点失败",
                "晶圆蓝膜反光异常或环形光源亮度衰减导致模板匹配分数低于阈值",
                "1. 清洁光学镜头并检查同轴/环形光源通道亮度；2. 核对当前料号 Recipe 模板是否与来料晶圆一致。",
                "Senior-FDE-Lin",
                "2026-12-14 15:10:00",
            ),
            (
                "ERR_MES_SKIP",
                "MES_GATE",
                "MES 过站拦截：批次未完成前置工序即尝试进站",
                "产线作业员误将未焊线料盒直接送入塑封机，或上一站扫码枪离线漏传 Track-Out",
                "1. 立即隔离该料盒核对实物状态；2. 若实物已加工但漏扫，经班长审批后补录历史过站；3. 若确实漏加工，退回前置工序返工。",
                "Senior-FDE-Zhang",
                "2026-12-18 13:05:00",
            ),
            (
                "ALM_PACK_7008",
                "PACKING",
                "编带机热封温度超限告警",
                "热封刀 PID 参数漂移导致载带封合强度过强或拉裂",
                "1. 暂停编带并检测热封刀实测温度；2. 执行载带剥离力测试（Peel Force）；3. 确认落在 20~70gf 规格内后恢复生产。",
                "Senior-FDE-Chen",
                "2026-12-22 17:30:00",
            ),
        ]
        conn.executemany(
            """
            INSERT INTO fault_cases (alarm_code, eqp_type, symptom, root_cause, sop_steps, confirmed_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            fault_cases,
        )
        conn.commit()
        print(f"[Antigravity] Seeded database successfully at: {target}")
    finally:
        conn.close()


def seed_if_empty(db_path: Path | None = None) -> None:
    """若数据库尚无设备数据则自动初始化仿真数据，支持 uvicorn 开箱即跑。"""
    target = init_db(db_path)
    conn = get_connection(target)
    try:
        cnt = conn.execute("SELECT COUNT(*) FROM equipments").fetchone()[0]
    finally:
        conn.close()
    if cnt == 0:
        seed_all(target)


if __name__ == "__main__":
    seed_all()
