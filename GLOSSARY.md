# 领域术语表（GLOSSARY — 半导体 EAP & MES）

- **MES（Manufacturing Execution System，制造执行系统）**：管理工厂生产主线的软件，负责工单下发、批次流转、过站防呆与全链路产品追溯。
- **EAP（Equipment Automation Program，设备自动化程序）**：连接工厂上层 MES 与底层机台（光刻机、固晶机、焊线机、ATE 测试机）的桥梁，负责采集机台数据与告警。
- **SECS-II / GEM**：半导体设备通信标准协议。SECS-II 定义消息结构（以 `SxFy` 表示，如 Stream 5 Function 1 代表设备告警），GEM 定义设备通用行为模型（状态、事件、配方）。
- **HSMS（High-Speed SECS Message Services）**：SECS-II 在 TCP/IP 网络上的高速传输层协议，包含 4 字节长度头 + 10 字节报文头。
- **S1F1 / S1F2**：Are You There / On Line Data，主机与机台之间的在线心跳检测报文。
- **S5F1**：Alarm Report Send，机台主动向 EAP 上报设备告警（包含告警码 `ALID` 与告警文本）。
- **S6F11**：Event Report Send，机台向 EAP 上报生产事件（如开始加工、加工完成、换料）。
- **T3 Timeout**：回复超时（Reply Timeout），主机发送主消息后在规定时间内未收到机台回复，常见于网络抖动或机台卡死。
- **工单（Work Order）**：客户或计划部门下达的生产任务指令，包含目标产品型号与计划数量。
- **批次（Lot）**：在产线上一起流转的一组晶圆或芯片集合，是 MES 过站管理的基本单位。
- **芯片（Die）**：从晶圆上切割下来的单个芯片颗粒，在封测厂追溯中往往关联原晶圆号（Wafer ID）与二维坐标 `(X, Y)`。
- **过站（Track-In / Track-Out）**：批次进入某台设备开始加工（Track-In）与加工完成离开（Track-Out）的记录动作。
- **漏站 / 跳站（Skip Step）**：批次未完成前置必需工序就直接进入后续工序的严重生产异常，必须由 MES 强拦截。
- **正向/反向追溯（Forward / Backward Traceability）**：反向追溯指由一颗不良芯片/客诉反查其经过的所有机台、工序与告警；正向追溯指由某台故障机台反查受影响的全部批次与芯片。
