# HMR-USV 四层角色体系审查 · 2026-12-18

审查对象为 D 盘 Unity_Project/1，未发现适用 AGENTS.md，工程无 Git 仓库。行号指增量修改前版本。实际样本取 S02 的 Mission_20261216T020650688Z_6996616aa40a4b8b83eb3f8a26642d28，32 s，共 256 个艇载帧。ProjectSettings/ProjectVersion.txt 为 6000.3.23f1。Packages/manifest.json 没有本次新增依赖。

|功能|状态|代码与证据|
|---|---|---|
|入口与版本|已实现且可复用|Assets/Editor/MainOceanEditor.cs:30–39 打开 Assets/Scenes/MainOcean.unity，重建需要显式开关。Assets/Scripts/DataCollection/MissionRunner.cs:153–175 读取编辑器偏好或批处理参数，V12 优先于 Sea，最终同一 Runner。没有证据表明每次普通 Play 都使用 S02。Tools/MaritimeV13/README.md:1–9 是离线版。|
|布局与行为|已实现且可复用|MissionRunner:199–270、428–465 从 SeaProfile、Traffic、ScenarioBuilder 加载布局和预设航线，规划、动态避碰后 UsvPlatform.cs:25 统一提交状态。V12 默认 Oracle/Ideal，仿真接触和脚本轨迹不能证明独立视觉感知。|
|角色|部分实现|Environment/SeaProfile.cs:32–42 按物理艇绑定相机和角色。MissionRunner:287–294 的 ABC 只服务旧实验。CapturePlan.cs:35 按搜索角色扫视。SeaRecorder.cs:132–179 搜索看扇区，识别筛大且较完整的框，跟踪优先连续目标。MaritimeEvents.cs:136–198 有逐目标历史与跨视角时间。没有统一授权、六排列或独立在线任务评价，固定航线、相机与难度存在混杂。|
|观测与真值|已实现且可复用|BoatLog.cs:77–117 分流含噪定位/惯性与理想值。MissionRunner:466–496 同 tick 写相机、目标位姿、传感器和 Observe。ResearchRecorder.cs:89–98 和 SeaRecorder:116–130 写位姿、实例像素、框、掩膜、可见率与距离。|
|估计及通信|已实现但需要修正|SeaRecorder:164–165 关联使用 obstacle_id，S02 首帧 candidates 直接含 DYN_01。Communication/HandoffTrial.cs:39–79 由可见性事件触发，同步写两端 PeerJournal.cs:16–34，缺延迟、来源和接收门控。历史记录只能用于评价。|
|权限|部分实现|Tools/input_policy.py:24–91 限定本艇、UTC、字段和路径，Tools/test_phase2.py:26、verify_benchmark.py:16 有注入检查。原策略无法单靠声明识别重命名真值、同刻先后或假造同伴来源。|
|构建和质量|部分实现|Tools/role_samples.py:66/84/134/197、benchmark_archive.py:18、benchmark_qa.py:40–198、benchmark_split.py:9、benchmark_release.py:127/221、research_data.py:26/52、stage2_index.py:84、verify_mission.py:28 和 Schemas/Dataset_*.schema.json 属历史协议。V13 features.py:8、selection.py:7 处理视觉和事件。缺跨协议统一输入与合法混合索引。|
|真实多设备、视觉模型推理|尚未实现|PeerJournal 仅本地文件，research_data 的注册入口无运行证据。实际推理硬件性能无法确认。|

## 原有数据流及隔离边界

场景配置、布局种子 → 生成实例与脚本运动 → 全局位置、类、速度、姿态 → 投影、遮挡、掩膜、目标框 → 离线角色事件与交接评价。  
平台运动 → 含噪 GPS / IMU 与艇载 RGB → 本艇观测。仿真接触 → 航迹估计与规划控制 → 动作和安全联锁日志。旧消息由场景事件触发。  
原始归档 → V13 关键帧与时序索引 / 旧协议分组审核 → 授权输入与独立标签 → 未来评测。未见已运行的模型指标。

禁止将实例号、目标状态、框、类别、历史真值推导结果、预设答案、俯视图、未收消息、他艇原图、未来状态、文件路径或种子透传。像素纹理和颜色可能与资产类别相关，需通过外观分组进一步检查，字段过滤不能消除此类偏差。

## 增量实施与验收

1. B–G 在 Configs/roles.json、MissionRunner、RoleChannel 和 PeerJournal 接入本艇权限、角色轮换、独立计时及因果通信。只允许新航次写入，验收新日志及接收顺序。
2. H–K 新增 Tools/role14*.py、Schemas/Role14。复用原时钟与观测策略，先分组再构建 S/R/T、Mixed 和独立 Oracle，验收连续窗口与无答案输入。
3. L–M 检查旧 S02 和必要的一次短轮换，异常注入、真实样本回读、文档与证据归档。没有真实预测时保留空指标。
