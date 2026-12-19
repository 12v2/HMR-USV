## 未来实验接口


原始 Qwen3-VL-Instruct、整体混合、混合加角色指令、三个角色专属模型共六套预留配置。固定初始模型与规模、硬件、测试组、输入权限、视觉分辨率、输出长度与预算。单模型和系统总预算分开记录。as_qwen3_vl 仅组装内存中的图像和文本，未验证实际处理器。



|角色|预留指标|
|---|---|
|environment_search|target_recall、first_visible、geometric_coverage、repeated_coverage、missed_rate、search_distance|
|target_recognition|accuracy、macro_f1、precision、recall、rejection_accuracy、attribute_accuracy|
|target_tracking|HOTA、IDF1、ID_switch、continuity、reacquisition_time、handoff_success、ADE、FDE|


协同保留任务成功率、耗时、端到端响应、通信量、时延、协同增益。推理保留均值、P50/P95/P99、吞吐、超期率和内存峰值。本期仅计算几何覆盖、可见时间、平台采样距离及消息统计。无预测结果，模型精度和推理实时性均 unavailable。