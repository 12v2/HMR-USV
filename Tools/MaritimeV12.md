# Maritime V1.2 采集操作

**当前存储入口**　见 [统一存储说明](../STORAGE.md)。从工程根目录运行 python -B Tools/hmr_storage.py 查看有效配置。@raw、@datasets、@roles 和 @experiments 对应各存储分区。PowerShell 中请给这些参数加引号。

在 Unity 6000.3.23f1 中打开 Assets/Scenes/MainOcean.unity。选择 **HMR-USV → Scene Dataset → Maritime V1.2**，选海域、仿真时长，再点「选择并开始采集」。窗口保留选项，下一次普通播放仍使用该配置。用「恢复原始 mission 配置」还原，或通过相邻的 Maritime V1 菜单选择旧方案。

每次播放在配置的 collectionRoot 下新建 MaritimeV12/Sxx/Mission_时间_GUID。采集位置从 storage.json 的 raw 读取。先用 survey 确认机位和交通，再按需运行 5、15、30 分钟档。时长均指 50 Hz 仿真时钟。原始三艇航行任务规划窗口仍为 18 秒，到达后驻留，外部交通和传感器继续。未到达、保护拦截或停止不代表采集完整，须分别核对。

| 参数 | 位置和含义 |
| --- | --- |
| 场景 | Configs/MaritimeV12/Sxx.json 指定角色、机位、光照、任务区、目标点与初始航行时长。Layouts 指定布局、种子、海况和静态物件。S04 的两座桥另在 clearances.json 配置净空。 |
| 交通 | Traffic 中的 Voyage 依序执行平面航点与分段速度，按转向上限和加速度变化。roughness 简化速度和艏向扰动。berthId 指定泊位，末节点低速停妥才产生 moored，停留后启程产生 departing。 |
| 资产 | library.json 分开记录业务类型、可见外观、碰撞包络和运动参数。object_catalog.json 管理静态形状和通航策略。assets.json 及 ExternalAssets/LICENSES/MaritimeV12 保存出处和哈希。 |
| 时长 | capture.json 的 survey 为 32 秒，沿用三艇场景相机。5min、15min、30min 采用 480×270 @ 1 Hz、768×432 @ 1 Hz、400×226 @ 2 Hz 和 640×360 @ 1 Hz 俯视，不降低 GPS 或 IMU 频率。 |
| 采集控制 | 保存间隔默认 2 仿真秒。每 60 秒封存一个分段，磁盘预留 2048 MiB，空间不足时报错。磁盘预留值不等于全航次所需容量。 |

## 对齐与隔离

每个样本按 mission_id、scenario_id、usv_id、role_id、sensor_id、frame_id、timestamp_utc 关联。simulation_tick 是同一航次跨艇和跨传感器的时基。不同频率不可直接用 Frame ID 对齐。同一目标另加 target_id、physical_instance_id。物理实例编号须与 Mission 联用。保留旧协议，各艇 RGB、GPS、IMU、Platform 和 GroundTruth 原样分开。原始帧索引中的角色通过 Task/role_assignment.jsonl 关联。标定按艇、传感器、帧号和 UTC 读取 GroundTruth/cameras.csv，搜索相机往复偏航，使用当帧外参。

| 新目录 | 记录的含义 |
| --- | --- |
| MultiViewCorrespondence | 同一 tick 至少两艇对同一实例有可见像素，observations 给出原帧、掩码、标定、角度和真值。three_distinct_views 要求三艇均可见且最大两两视角差达到配置阈值。 |
| LongTermTracking | 跟踪艇每个采样帧 × 每个目标，保留不可见状态、上次可见时刻和间隔，按身份和 tick 排序。 |
| MultiObjectInteraction | 接近、对向、同向与顺序变更等几何关系变化。不能据此判定法规意义上的追越。 |
| OcclusionEvents、ReappearanceEvents | 投影存在而可见像素为零的遮挡起点。重新出现须有先前可见记录和至少一帧间断，was_occluded 区分间断中是否发生全遮挡。 |
| DockingEvents、VesselBehavior | 泊位事件、5 Hz 运动及联锁状态。靠泊事件可在采样点间追加。 |
| SceneComplexityMetadata | 环境、时长档、船只数量、布局种子及库、净空、交通源配置快照。场景级记录使用 SCENE 与 environment。 |

RoleTasks/SearchCoverage 按相机视锥统计所扫网格，不扣遮挡和陆地区域。首次发现是本艇首次几何可见。RoleTasks/Identification 记录可见类别、相似实例和距离，clear 表示未截断、至少 100 可见像素且可见比不低于 0.8。RoleTasks/Sequence 要求先搜索、再获得清晰识别帧、再有跟踪艇连续可见证据。以上均为仿真标注，严禁作为艇载输入。海面反射、雾和极小目标需要人工抽查。模拟保护和交通停止分别见 ShieldInterceptions 和 DynamicObstacleGroundTruth 中的 simulator_halt。

## 复核和归档

在工程根目录使用 Python 3.11、NumPy 和 Pillow。下面的变量分别指向一个已关闭的原始航次、临时复核输出和正式复核输出。两个输出目录必须尚未存在。正式输出与原始航次位于同一盘，引用按原始航次目录解析。

```powershell
$id = [Guid]::NewGuid().ToString("N")
$audit = Join-Path (python -B Tools/hmr_storage.py experiments) "Reviews/$id"
$review = Join-Path (python -B Tools/hmr_storage.py datasets) "Working/$id"
# $mission 为已关闭的 Mission 绝对路径
python -B Tools/test_maritime12.py
python -B Tools/maritime12_review.py $mission --out $audit
python -B Tools/maritime12_index.py $mission "$audit/quality.json" $review
```

质量检查读取分段清单并复核 RGB、掩码、各传感器时钟、动态身份和观测关联。第二步索引核对三角色原始证据，解析 JSON、JSONL、CSV 并生成 raw.sha256、role_chains.jsonl、quality.json。raw_ref 从复核目录定位到原始航次。审核成功只说明通过列明的采集检查。任务中断即使已写部分完整也不计为完成。

原始流沿用原始文件名。Segments/part_*.json 记录每个流的 [first_byte,end_exclusive) 和 [start_tick,end_exclusive)，后续段用原文件表头。新事件按分钟独立写 part_*.jsonl。清单发布前先刷新并写入临时文件。正常停止时会提交不足一分钟的尾段。进程崩溃或断电时仅以可解析且文件范围齐全的清单为依据，保留所有未提交尾段并单独复核。不要拼接或重写原航次，重新启动另开 Mission。

自动运行沿用 HmrUsv.MainOceanEditor.RunSmoke，参数为 -hmrV12 S08 -hmrWindow survey -hmrSeaBatch 自定义批次。-hmrStopTick 3237 用于受控中断复测。不要与同一项目的交互式编辑器并发启动批处理。
