# HMR-USV · MainOcean

## Role14 · S02 单全景采集

打开已保存的 MainOcean，选择 HMR-USV → Role14 Port → Collection。默认只显示俯视，三路艇载 RGB 按独立采样时钟记录。Debug 可切换指定视角。启动、隔离规则、短航次对照与验收状态见 [港口采集说明](Docs/Role14/PORT_COLLECTION.md)。正式采集前仍需核实新版 Unity 实跑与图像对齐。


**当前存储入口**　见 [统一存储说明](STORAGE.md)。从工程根目录运行 python -B Tools/hmr_storage.py 查看有效配置。@raw、@datasets、@roles 和 @experiments 对应各存储分区。PowerShell 中请给这些参数加引号。

在 Unity Hub 中添加并打开 当前工程，编辑器选择 `6000.3.23f1`。打开 `Assets/Scenes/MainOcean.unity` 并进入 Play Mode，场景自动采集一次任务。再次运行会产生新的 Mission ID。

本次正式角色发布使用协议 4。旧交接场景的运行入口与标签定义见 [跨艇目标交接采集说明](STAGE2.md)。

## Phase 2 角色 Benchmark（协议 4）

Phase2 历史发布目录位于 `@roles/Phase2/`。每个 `Dataset_S/`、`Dataset_R/`、`Dataset_T/` 含 `train.jsonl`、`val.jsonl`、`test.jsonl`、`ood_test.jsonl`、`manifest.json`、`schema.json` 和 `quality.json`。所有派生样本的引用都相对 `@roles/Phase2/` 解析。迁移时复制整个目录。图像为单独 PNG，连续视频以有序的原始帧序列表示。任务帧存于 media，掩膜衍生监督、真实裁剪、标定、轨迹、事件、同步明细和来源快照存于 evidence。原始掩膜由原档案与摘要回查。

### 角色与观察范围

| 数据集 | 输入及样本单位 | 监督的生成与含义 |
|---|---|---|
| S 环境感知与区域搜索 | 当前本艇图像及决策前最近的加噪 GPS、IMU，一条对应一个相机帧 | 可见对象与框、在量程内首发现、他艇已发现后的本艇首次重复发现、持续观察、覆盖状态。20×20 栅格以西南为起点，X 向东递增，Z 向北递增。以海平面格心在相机视锥及配置距离内估计当前与累计几何覆盖。该近似忽略水面与物体遮挡，实际发现另由掩膜与量程判定。 |
| R 目标识别与精细感知 | 一帧内一个有可见像素的实例，推理仅取全帧及本艇观测 | 核验 VRX 网格 SHA-256 与逐对象材质后登记 WAM-V、双浮筒、视角和外观质量。视角为从目标船首到相机的水平夹角，0° 为正前方，180° 为正后方。可见像素不足 64 时监督为 abstain，保留资产真实类别，标为信息不足；截断或遮挡超过 25% 时标 limited。当前只有一种船型，未知物体任务仅有可判读性拒识样本，缺少真实未见类别，无法估计跨船型分类或开放集泛化。 |
| T 目标跟踪与连续态势分析 | 单艇、同一物理目标、固定 4 秒非重叠窗口，保留尾窗，至少两帧可见。决策时刻为最后一帧 | 全序列帧号、边界框、可见/部分遮挡/全遮挡/视野外、运动、轨迹、关联与重捕获。track_id 关联航次、观察艇及目标。交接事件引用包含原始报告与相关失视；失败关联按真实一致性计。存在下一同步帧时用其世界位置作预测监督，时间必须严格晚于决策。 |

三份正式 JSON Schema 位于 `Schemas/`。每行保存 Mission、Scenario、Experiment、Batch、物理艇、角色、原始帧号和 UTC。S 的 target_id 是可见目标列表，负帧为空；R、T 同时保留航次内 target_id 和稳定 instance_id。像素框使用左上起点、右下开区间。距离和坐标用米，速度用 m/s，角度用度。

模型只能使用默认加载器返回的观测。local_observation 中每个输入记录按 source_type、source_usv、source_sensor、observation_timestamp、arrival_timestamp、decision_timestamp、information_scope、allowed_for_inference 和 value 验证。一个记录内的数值共享其来源。模拟本地采样即到达，历史满足观察时间 ≤ 到达时间 ≤ 决策时间。仅允许本艇 RGB、加噪 GPS/IMU 和已收的受限同伴状态。原始历史与 visual_notice 使用了真值掩膜，旧版与新版加载器均将其排除。默认加载结果的 path、帧号、时间、艇号与角色来自经过验证的 RGB 记录。T 的 inputs 含有序帧；history=True 提供其严格早于决策的帧视图，messages=True 只返回合规的收件。当前数据无可用的非真值同伴状态。

```python
from pathlib import Path
import sys
sys.path.insert(0, "Tools")
from research_data import load
from hmr_storage import paths
root = paths().legacy_roles
item = next(load(root, "Dataset-T", "test"))
assert (root / item["path"]).is_file()
# 仅在评测侧显式读取标签
label = next(load(root, "Dataset_T", "test", include_supervision=True))
```

### 时钟、审核与划分

Unity 在所有艇载相机采样 tick 的并集写入 `TargetTrajectories/rgb_poses.jsonl`。原轨迹和传感器通道各自按原频率采样。同一步三艇共享真实状态快照。协议 4 以目标 ID 与仿真 tick 关联，并校验 UTC。旧档案用精确仿真时钟。每对记录 requested_timestamp、matched_timestamp、matching_error（毫秒）、matching_method、synchronization_status，阈值由 `Configs/benchmark.json` 控制，当前为 0 ms。缺失和超限记 invalid，拒绝相关帧或窗口，不插值。新航次可查 `reports/synchronization.json` 和 `evidence/<Mission ID>/sync.jsonl`。

每艇独立经过 recorded、structurally_valid、label_validated、benchmark_approved。三个角色独立授权。审核检查 PNG 全解码、像素摘要重复、曝光、标定、可见区域与框、连续轨迹、身份和消息收发时间。图像若近黑或近白像素占比达到 98% 则拒绝。完全相同的跨集合图像阻止发布。同集合重复在质量报告计数。只有旧协议获批且摘要一致的旧档和具有相机时刻快照的完整新航次才可参加本轮候选审核。无稳定目标实例 ID 的 Baseline 航次不作为独立测试数据。

本轮将种子 812、813 及共享实例的重放连为训练组。验证、测试、OOD 使用新航次与独立实例，种子依次为 42021、42022、42023。OOD 预先限定 sunIntensity=0.52 且 waveWeight=0.64，以实际环境日志复核。ID 使用 1.15 与 0.35。每个集合仅 1 个独立连通组，适用于验证发布流程与基线，报告统计时须披露独立航次数和组数。新种子应在采集前登记划分，若与旧组共享实例会继承该组；冲突则拒绝。数据不足时保留空集合并在 manifest 中记录。 

### 重现与验收

环境为 Unity 6000.3.23f1、Python 3.11、NumPy、Pillow、jsonschema 4.17 或更新版本。使用具备图形设备且未被编辑器占用的工程运行采集。现有原始档案可直接用于发布。每次重新采集会产生独立航次，固定原始根目录与策略可重建同一份派生数据。新发布请使用独立空闲路径，保护已冻结版本。

```powershell
python -B Tools/research_batch.py "$env:UNITY_EDITOR" (Get-Location).Path Configs/phase2_batch.json
python -B Tools/benchmark_release.py "@roles/Phase2_replay" --raw "@raw/Validation/Stage2Validation/Raw" "@raw/Validation/Phase2Validation/Raw" --approve Dataset_S Dataset_R Dataset_T
python -B -m unittest discover -s Tools -p test_phase2.py -v
python -B Tools/verify_benchmark.py "@roles/Phase2" --report "@experiments/Reports/acceptance.json"
```

不传 --approve 时只审核，样本须经对应角色批准才进入正式集合。发布目录中 `examples/` 提供三套样本，`reports/` 提供路径、同步、分组及 OOD 报告。验收脚本验证文件摘要、原图裁剪一致性、四类泄漏注入和全局相机拒绝。旧分发器 `research_data.py` 的命令行与 `stage2_qa.py` 用于历史协议，新增审核输出至 @experiments/Stage2QA；正式发布流程只读归档。

## 船艇设置

所有船艇运行参数位于 `Configs/mission.json`。同一 WAM-V 船型装配三种模拟相机，三艇分别沿西、中、东三条平行搜索线航行，艇载摄像头均朝前。

| 船艇 | 角色 | RGB 分辨率 | 垂直视场 | RGB | GPS | IMU |
|---|---|---:|---:|---:|---:|---:|
| USV_01 | environment_search | 960 × 540 | 75° | 2 Hz | 5 Hz | 25 Hz |
| USV_02 | target_recognition | 1920 × 1080 | 27° | 1 Hz | 5 Hz | 25 Hz |
| USV_03 | target_tracking | 800 × 450 | 49° | 5 Hz | 5 Hz | 50 Hz |

默认预热 1 秒，采集 76 个仿真秒。各传感器采样频率须整除仿真步频。同步 PNG 编码可能使墙钟运行时间长于仿真时长。相机和预览渲染需要图形设备。

## 协同搜索

默认海域为 400 × 400 米，6 个静止目标与障碍物采用同一随机位置分布，另有 16–20 个随机静止障碍物。布局为三条平行航线预留通行空间。目标和障碍物均复用 VRX WAM-V 船模，色调独立于类别采样。配置中的 search.seed 为 0 时每次随机，使用归档中的非零随机种子可复现布局。

任务归档中的 search_layout.json 包含实体位置、方向和种子。search_observations.csv 记录在艇载 RGB 采样时刻，进入相机视野、在检测距离内且具有实例级可见像素的目标。像点采用左上角为原点的归一化坐标，first_discovery=1 表示三艇联合记录中的首次发现。Overview/RGB 保存 1 Hz 俯视帧和索引。

## 数据目录

```text
@raw/
  latest_mission.txt
  USV_01/                 # 最近一次完成任务的副本
    RGB/
      frames.csv
      frame_000001.png
      ...
    GPS/gps.csv
    IMU/imu.csv
    Platform/state.csv
  USV_02/                 # 同上
  USV_03/                 # 同上
  Mission_<UTC>_<UUID>/
    MainOcean.png
    mission_config.json
    mission_report.json
    USV_01/               # 本次任务的原始采集记录
    USV_02/
    USV_03/
```

CSV 中的 `timestamp_utc` 等于任务第一个仿真步的 UTC 起点加上当前仿真步的经过时间。跨艇同一仿真步的时间戳一致。RGB 编号从 1 起，`frames.csv` 关联编号、PNG 文件名、仿真步和时间戳。

GPS 标记为 `SIM_GPS`。Unity +X 对应东，+Z 对应北，+Y 对应上。以 JSON 中的经纬度和 WGS84 椭球高为地理原点，将天线世界坐标经 ENU 和 ECEF 转为经度、纬度、椭球高。高度不可用的设置会保留空字段。

IMU 标记为 `SIM_IMU`。姿态输出 Unity 机体系到世界系的 XYZW 四元数。机体轴为右、上、前。角速度由模拟轨迹的姿态变化计算，线加速度由运动方程求得，再转入机体坐标系。另记录计入重力项的比力。姿态、角速度和加速度的高斯噪声标准差及采样频率可配置。这些数据属于仿真传感器输出。

平台状态包括船艇 ID、任务角色、世界 XYZ、顺时针北向航向、速度和任务状态。艇体采用配置的运动轨迹，近海视觉波浪由 Crest 渲染。

## 运行数据检查

在项目目录使用 Python 3.10 或更高版本运行 `python Tools/verify_mission.py "@raw"`。可追加 Mission ID 校验指定任务。脚本检查 PNG 头和分辨率、CSV 样本数、时间戳、传感器标记、任务报告和最近任务输出路径。

素材来源与改动见 `ExternalAssets/LICENSES/SOURCES.md`。


## 原始归档与历史研究接口（v2/v3）

当前任务为协同搜索。初始角色依次为 environment_search、target_recognition、target_tracking。物理 ID 使用 USV_01 至 USV_03。角色是 mission.json 中的独立字段，可在下一航次重新分配。Task/events.csv 记录本次实际分配。现阶段三个角色共用场景采集逻辑。

原始档案使用 @raw/Mission_*。同步字段为 mission_id、scenario_id、usv_id、sensor_id、frame_id、timestamp_utc。frame_id 在各传感器内计数，跨流通过 UTC 或 simulation_tick 对齐。OVERVIEW 和 SCENE 是观测来源标识。PNG 通过同目录 frames.csv 连接这六个字段。search_observations.csv 是场景几何可见性标签；同一 RGB 帧可对应多个 target_id。

每艇 GPS、IMU 为带噪模拟观测；每艇 GroundTruth/gps.csv、imu.csv 是同一采样时刻的理想值。GPS 噪声在东、上、北方向加入，再转 WGS84。IMU 记录 XYZW 机体系姿态、rad/s 角速度、m/s² 线加速度和比力。Platform/state.csv 是平台运动真值。TargetTrajectories/poses.csv 直接读取场景目标变换，包含所有目标。GroundTruth/cameras.csv 记录每个 RGB 帧的 K 参数、分辨率、双轴视场、安装位姿和实时世界位姿。像素中心从 (0,0) 起，K 的斜切与畸变系数为零。外参保存为相机到父节点和相机到世界的平移与 XYZW 旋转，Unity 轴为右、上、前；投影到图像时翻转 Y。俯视相机无艇体父节点。

Configs/research.json 配置实验、批次、场景 ID、场景版本、ID/OOD 条件、日照强度、FFT 波权重、GPS 噪声与轨迹频率。每航次保存两份配置、UTC 起止、search_layout.json 的实际布局种子和 mission_config.json 的噪声种子。使用非零布局种子复现布局。Provenance 保存原场景、第三方来源和项目文件 SHA-256；实际目标组合由布局中的 kind/id、WAM-V 资源及材质配置确定。复现还需要保留匹配哈希的项目版本。旧航次延用旧格式。

从工程目录运行 python Tools/research_data.py "@raw" "@roles/Stage2New" 生成独立派生索引。统一入口 load(root,dataset,split) 按 Dataset-S/R/T 和集合逐帧返回原图路径及关联键。用这些键接入场景标签、目标轨迹和窗口历史。训练前按实际研究问题构造监督样本。分组单位为整航次，同一场景及布局种子的重放也绑定在同一集合。ID 组按哈希分入训练、验证、独立测试；预先声明的 OOD 条件整组进入 ood_test。小样本可能有空集合，正式评估应先固定独立场景种子与 OOD 条件。

ModelRegistry.register(role,name,version,adapter) 仅登记未来的独立模型适配器。PeerJournal 由各艇各自持有，用同一个 message_id 关联发送方与接收方记录。实际网络、推理和角色协商属于后续实验。现有 MissionRunner 是仿真时钟与记录器。

批量采集入口为 python Tools/research_batch.py <Unity.exe> <未被编辑器占用的工程目录> <plan.json>。计划是 JSON 数组，每项含 mission、research 配置覆盖项。嵌套字段整体替换。每项独立启动 Unity、生成新的 Mission ID。固定 experimentId 比较实验条件，通过 batchId 区分重复批次。

### 小论文实验衔接

首先冻结原始航次和划分清单。Dataset-S 的样本可取连续环境观测及分区搜索状态，评估首次发现时间和目标发现率。Dataset-R 通过帧键关联几何标签，评估不同相机及场景条件下的识别性能。Dataset-T 使用连续帧、目标轨迹和相机外参，构建时序关联与跟踪评测。默认基线的目标静止。动态与遮挡试验通过第二阶段配置运行。三种用途均应保留角色与物理艇 ID 两个维度，以区分角色变化和传感器域差异。

最后在相同留出航次或匹配随机种子的闭环回放中比较单艇、三艇无通信、三艇 P2P 条件。使用各艇自己的消息日志统计消息量和延迟，按航次汇总任务完成率和耗时。验证样例位于 @raw/Validation/ResearchValidation，与正式采集目录独立。

## 2026-12-18 · Role14 增量预览

Maritime V1.2 采集可通过 -hmrRotation A 至 F 切换角色。默认 A，角色与网络参数见 Configs/roles.json。V1.3 整理和协议 4 均保留。使用 [构建说明](Docs/Role14/ROLE_DATASET_CONSTRUCTION.md)、[权限边界](Docs/Role14/ROLE_BOUNDARY_MATRIX.md)、[审核记录](Docs/Role14/ACCEPTANCE_REPORT.json) 和 [中文报告](Docs/Role14/HMR-USV-Role-Implementation-Report.html)。预览只供核查。禁止直接把样本整行送入模型。使用 Tools/role14_loader.py 的普通推理接口。

## Role14 数据质量专项

在仓库根目录执行 `python Tools/role14_review.py`，打开 [本机审核页](http://127.0.0.1:8765/)。先阅读[资产复核说明](Docs/Role14/Quality/ASSET_REVIEW_GUIDE.md)和[图像抽样说明](Docs/Role14/Quality/IMAGE_REVIEW_GUIDE.md)。不要把审核预览计入正式 RGB。

原有预设继续生效。Maritime V1.2 启用角色任务时可额外指定 `-hmrDuration Recognition`。可用 SmokeTest、Recognition、Search、Tracking、Handoff、IntegratedMission 和 LongDuration。批处理单条配置可选 duration_profile。没有显式选择时不自动延长任务。

查看[专项报告](Docs/Role14/Quality/Role14-Quality-Report.html)、[联锁和真值审查](Docs/Role14/Quality/ORACLE_DEPENDENCY_AUDIT.md)及[中文监督构建流程](Docs/Role14/Quality/LANGUAGE_SPLIT_PROTOCOL.md)。预览导出使用 `python Tools/role14_language.py SOURCE_RELEASE NEW_OUTPUT --preview`。该版本未完成 Unity 实采验收。
