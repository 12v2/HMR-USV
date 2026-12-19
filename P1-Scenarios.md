# HMR-USV P1 场景试验使用说明

**当前存储入口**　见 [统一存储说明](STORAGE.md)。从工程根目录运行 python -B Tools/hmr_storage.py 查看有效配置。@raw、@datasets、@roles 和 @experiments 对应各存储分区。PowerShell 中请给这些参数加引号。

本阶段为 MainOcean 增加可重复的静态布局、对象清单、通航检查和独立验收。使用 Unity 6000.3.23f1 与现有 Built-in 管线。工程试验数据请与正式 Benchmark 隔离。

## 选择场景

1. 打开原有项目与 Assets/Scenes/MainOcean.unity。等 Unity 完成脚本编译。
2. 退出播放模式，点击 HMR-USV → Next Play Mode → P1 → S04 Narrow channel，再点 Play。场景在播放时生成。菜单选择保存在本机 EditorPrefs，会一直沿用至重新选择。
3. 用同一菜单选择 S02 Commercial harbor 等场景。选择 Next Play Mode → Baseline 回到原先的 400 m 搜索对照。不要执行重建场景操作。
4. 顶部为俯视监控，下方为三台艇载第一视角。艇号及 found 仅为监控信息，不写入原始 PNG。found 沿用原有实例像素与 145 m 距离门限，按真值目标去重。该数值无法证明识别成功。

| 配置 | 空间试验重点 | 局限 |
|---|---|---|
| S01 | 760 m 方形海域、165–495 m 初始最近艇距离、稀疏漂浮物 | 远目标可能全程不在发现范围 |
| S02 | 双岸、7 处码头、装卸结构、系泊点与停泊艇 | 港口为工程几何，船模仅 VRX WAM-V |
| S03 | 岛群、礁石、暗礁与浅滩 | 使用保守包围盒，浅滩默认禁航 |
| S04 | 72 m 宽双岸航道、6 个桥墩、三条直航线 | 未引入未经确认的浮标模型 |
| S05 | 6 个目标与 32 艘干扰艇 | 当前同型、静止，待补船型和 P3 交通 |
| S06 | 网具、养殖设施、漂浮集装箱、木材、桶等混合区域 | 漂浮物位置暂时固定 |
| S07 | 日照强度、FFT 波浪权重、线性雾和环境触发区 | 雾对艇载画面全局生效，分区仅登记。未做物理气象或能见度标定 |
| S08 | 岸线、码头、岛屿、桥墩、危险区混合 | 还没有动态航流 |

## 参数与复现

- 入口继续读取 Configs/mission.json 和 Configs/research.json。可在 mission 副本中增加字符串字段 scenarioProfile，例如 S02。批处理用 -executeMethod HmrUsv.MainOceanEditor.RunSmoke -hmrMission "绝对路径" -hmrScenario S02 -hmrLayoutSeed 28102。使用启用图形设备的 -batchmode，不加 -nographics 或 -quit。建议用独立的 collectionRoot。P1 与原版 search.trial 配置互斥。
- Configs/Scenarios/S01.json 至 S08.json 中 areaMeters 是正方形边长，坐标以米计，+X 朝东、+Z 朝北。三艇在 X 等于负 laneSpacing、0、正 laneSpacing 处同时从 startZ 向北以 speed 行驶。时长继承任务配置。当前只支持直航。改变范围、速度或时长后若航程越界会在开航前报错。
- seed 必须为非零整数，-hmrLayoutSeed 可覆盖它。要复现一次命令行覆盖的运行，请使用归档 scenario.json 中的实际 seed 和相同的原始配置、代码及 Unity 版本。固定参数可重建布局，不承诺海浪与 GPU 渲染逐像素一致。
- pieces 为固定组件，支持绝对 x、z、宽度 width、高度 height、深度 depth、角度 heading、抖动范围 jitterX 和 jitterZ、可选 instanceId。尺寸为零时使用类别默认值。scatterCount 是额外散布数量，scatterTypes 是可选类型。目标使用另一条随机流，距离带指目标出生点到最近艇初始位置的水平距离。distribution 控制散布，可选 uniform、corridor、clustered。非平凡的固定布局差异由 pieces 控制。
- Configs/object_catalog.json 有五类、24 项。6 项 pending 包括两种浮标和四种新船型，配置引用未批准类型会明确拒绝。海面沿用 Crest，艇沿用 VRX，岸线和设施等简化几何用于通航与遮挡工程测试。禁止用这些近似几何冒充真实视觉类别样本。类型的 movable 描述可移动性，实际运动查看 motion_state。
- Easy、Medium、Hard、Extreme 是预设标签。weather、seaState、light 是说明字段。当前生效量是 sunIntensity、waveWeight 与 visibilityMeters，后者小于 1200 时启用线性雾。雾与标注分离，几何可见不代表恶劣天气中可辨识。低能见度环境区为提示性触发区。
- P1 用静态对象旋转后的世界轴包围盒与船体半径加安全余量做整段线段相交检查，两艇按同时刻的相对距离解析求最小值。默认半径 3 m、安全余量 1 m。手工组件重叠、重复身份、越界、直航走廊堵塞会拒绝生成。随机物体会重试并在无解时报告失败。此过程会产生直航通道偏差，不能用于测量自主避障。旧版 Baseline、交接与运动配置沿用原有逻辑，不受 P1 保护。

## 输出和审核

默认输出位于 @raw/P1/<场景编号>/Mission_*。沿用每艇独立 RGB、GPS、IMU、平台状态和原始真值，另存下列证据。

- scenario_source.json、scenario.json 和 object_catalog.json 存放源配置、实际参数和对象定义。
- waterway.json 和 GroundTruth/objects.jsonl 记录类型、实例身份、尺寸、姿态、视觉、可动性和碰撞区域。size 是旋转后的保守范围，local_size 是碰撞盒本地尺寸。区域触发器不一定有可见外观。物理实例 ID 默认为场景、种子、对象编号组合，不能据此断言船模资产独立。
- navigation.json 采用约 2 m 网格，行从南向北、列从西向东。1 表示加上船体和安全余量后不可进入。四邻域连通性仅用于评估。连续计算仍是航行预检依据。真值地图和俯视图均不得输入模型。
- Task/role_assignment.jsonl 单列稳定艇号与初始角色。采集完成不等于发布批准，P1 仍需后续新版发布协议。不得手动伪造 trial 或更改审核状态绕过筛选。

## 测试

用 Unity 的 -batchmode -projectPath "工程绝对路径" -executeMethod HmrUsv.ScenarioChecks.Run -quit 运行编辑器测试。覆盖每场景 3 个种子各生成 2 次、任务回读、通航连通性、过窄开口、非法位置、重复实例、两艇冲突和原有角色组解析。

在工程根目录运行 python -B Tools/verify_scenario.py "完整 Mission 目录" 验收已关闭航次。脚本复用旧版采集与掩膜检查，并核对 P1 归档、身份、时间轴及直航记录。运行 python -B Tools/verify_benchmark.py "@roles/Phase2" 复核已有正式发布包。
