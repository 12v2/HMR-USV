## 数据集构建与样本范围


    已关闭航次 → 时钟、图像、标定、真值检查 → 划分组
    → 按角色提取 → 来源复核 → Schema 校验 → JSONL 预览
    → 普通训练样本引用并集 → Mixed
    → 真值裁剪及单独索引 → Oracle_R

从工程根运行下列命令，使用新目录名。拒绝覆盖，不启动 Unity。

    python -B Tools/role14_build.py NewPreview MaritimeV12/S02/Mission_20261216T020650688Z_6996616aa40a4b8b83eb3f8a26642d28 MaritimeV12/S02/Mission_20261218T080824384Z_60cc0ad181904a3bad132b1470bf6192

04_Role_Datasets/Role14 下清单登记 02_Raw_Data 相对路径。Tools/role14_loader.py 的 load_search_dataset 等默认要求审核，显式 preview=True 才读预览。Release.checked 供离线复核。get_inference_input 只返回图像字节、本艇测量、相对时刻、状态和任务指令。监督与评价单取。

- S 最近最多三帧和累计标签。将分配矩形划为 16×16 格，在平均水面计算距相机不超过 150 m 的视锥覆盖。经过格按平台采样估算。重复率为至少两次进入视锥的格数除以总格数。首见为第一次像素可见，重复发现限定消失后再次可见。未计算遮挡面积和有效探测率。
- R 普通协议输入整帧，GT 框只作标签。oracle_crop 裁剪后核对像素并独立存放。可见像素少于 32 优先标证据不足，已知类别截断或遮挡超过 20% 标困难。清晰度未人工确认。未标注背景不造负样本。没有真实候选框。
- T 连续五帧，默认步长 2，命中事件也保留。未来 1 s 从决策后首个精确位姿取，末端不足时预测监督为空。184 窗口中 178 有完整未来。变化包括投影消失、遮挡、再现、转向和图像水平次序改变，水平交叉仅作候选。没有本艇估计轨迹或实际交接成功标签。
- common 为传感器可用性检查，collaborative 为消息年龄计算，属于诊断辅助样本。自然时间、灰度差分哈希、视角、事件、困难条件、连续窗口参数见 build_config.json。港口场景密集，S/R 本轮没有减少整帧数。
- Mixed 按源记录偏移引用，按 ID 去重。自然分布见 manifest，均衡 573 条，固定预算 120 条，20/65/15 选得 24/78/18 条。仅训练索引有采样选项，token_budget 空置。

## Role14 数据质量专项

在仓库根目录执行 `python Tools/role14_review.py`，打开 [本机审核页](http://127.0.0.1:8765/)。先阅读[资产复核说明](Quality/ASSET_REVIEW_GUIDE.md)和[图像抽样说明](Quality/IMAGE_REVIEW_GUIDE.md)。不要把审核预览计入正式 RGB。

原有预设继续生效。Maritime V1.2 启用角色任务时可额外指定 `-hmrDuration Recognition`。可用 SmokeTest、Recognition、Search、Tracking、Handoff、IntegratedMission 和 LongDuration。批处理单条配置可选 duration_profile。没有显式选择时不自动延长任务。

查看[专项报告](Quality/Role14-Quality-Report.html)、[联锁和真值审查](Quality/ORACLE_DEPENDENCY_AUDIT.md)及[中文监督构建流程](Quality/LANGUAGE_SPLIT_PROTOCOL.md)。预览导出使用 `python Tools/role14_language.py SOURCE_RELEASE NEW_OUTPUT --preview`。该版本未完成 Unity 实采验收。
