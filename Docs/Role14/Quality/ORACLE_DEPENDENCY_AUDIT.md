# Role14 真值依赖专项审查

依据初始提交 271bef6 及本次增量源代码。下表均为静态路径审查，尚未取得真实航次干预频率。

|类型与代码|来源、用途|影响控制、航迹、观测|普通推理与评测边界|
|---|---|---|---|
|A · Environment/MaritimeLibrary.cs、DataCollection/CapturePipeline.cs 的 Routes|布局、目标列表和预设交通路线|改变目标运动与相遇机会，间接影响三艇|保留生成条件，禁止向模型提供全局列表|
|A · USV/DynamicFleet.cs 的 Observe|真实位置、速度、航向、尺寸和对象编号生成传感器量测，避碰可用仿真关联|直接影响避碰及后续取景。Maritime 默认 Ideal|属仿真感知假设，不能声明纯视觉实测。原始目标 ID 不进入角色输入|
|A · Communication/PortTasks.cs 的 Sense、Guide、Look|匿名位置速度点迹、本艇 GPS/IMU、局部关联和已送达提示|影响搜索、接近、转台和跟踪|允许协议内估计及因果消息。不能将理想点迹视作模型检测|
|B · DataCollection/SeaRecorder.cs 的 Annotate、InstanceVisibility、MaritimeEvents|Transform、类别、真实实例、掩膜、框、跨艇可见性|仅记录和评价，不参与新增终止条件|只允许离线监督，Oracle_R 裁剪隔离|
|B · Tools/role14_build.py 的 inspect、tracking、samples|帧级真值、未来位姿、区域投影、标签与样本选择|不改变航迹，筛选会改变样本分布|只允许监督。候选框不证明身份，撤去凭可见性判断交接结果和下一象限的答案|
|C · MissionRunner.AdvanceFleet / DynamicFleet.Predict / RevisionExperiment.cs 的 SafetyAudit.Evaluate|候选艇体与场景、交通、其他艇实际几何间距|提交前中止，影响后续时长和图像分布|保留保护。DynamicLog 的 ShieldInterceptions 单列，不能计作自主成功|
|D · Communication/RoleChannel.cs、PortTasks.cs、Tools/role14_access.py|禁止真实类别、未来轨迹、全局编号或隐藏目标作为高层指令与普通消息|如果存在即污染决策、航迹及协同数据|按来源、字段、角色 ACL、创建、到达、过期与归档一致性过滤。脚本/人工/混合仅审计。数值伪装成估计量无法仅靠 Schema 排除，仍需可信采集来源|

## 复核方法

标准构建生成 MissionAudits。失败或被联锁拦截的航次独立运行下列命令，输出文件必须不存在。

```sh
python Tools/role14_events.py MISSION_DIR NEW_AUDIT.json
```

可加 --protocol 指定 sensor_based、sensor_based_with_safety_shield、human_assisted、scripted_oracle 或 mixed_dependency。缺失声明标为 unavailable。普通发布排除已知干预和辅助航次。自动联锁记录只表示拦截，记录中没有被替换的控制指令。已知区间按半开区间求并并裁到任务范围。未知结束时间不填持续秒数及占比，后续已记录帧和事件仅列为 potential_impact。缺日志不等于零干预。控制覆盖次数只指此处的否决机制，高层依赖缺计数时为空。

任务状态以状态和关联链切换计数，几何从不可见转为可见才记一次，报文以消息 ID 去重。首次报告按每艇首次候选通报统计。连续目标转向以相邻可见帧变化至少 10 度为代理。角色活动时间按每个不重复的 Sense 记录代表最多 10 tick 估算。消息接受不表示完成交接。真实身份切换、协同恢复、明确类别确认及其他缺少可靠证据的事件保留空证据计数，不可解读为已验证没有发生。
