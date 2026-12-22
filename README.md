# HMR-USV

**Role-Specialized Multimodal Data Collection for Heterogeneous Multi-USV Collaboration**

HMR-USV 是基于 Unity 的三艇海事仿真与科研数据采集工程。当前工作流以 Role14、E3-C 港口采集与单航次复核为主，包含 MainOcean、海事场景配置、船艇与港口资源、运动控制、传感器、真值记录和离线数据整理工具。

## [采集样例 · 三艘无人艇如何记录同一艘船](Docs/Samples/S02/README.md)

S02 商业港口，第 55 秒。下图从左到右依次为搜索艇、识别艇和跟踪艇的原始画面。点击标题查看对应的实例掩膜、连续帧、传感器记录、任务消息与航迹对照。

| 环境搜索 · 2 Hz | 目标识别 · 1 Hz | 连续跟踪 · 5 Hz |
|:---:|:---:|:---:|
| ![搜索艇](Docs/Samples/S02/rgb/USV_01_frame_000111.png) | ![识别艇](Docs/Samples/S02/rgb/USV_02_frame_000056.png) | ![跟踪艇](Docs/Samples/S02/rgb/USV_03_frame_000276.png) |

## 常用入口

打开 [MainOcean](Assets/Scenes/MainOcean.unity)，先检查 [数据路径](Configs/storage.json)。采集和离线审核可以分别运行。

| 需求 | 入口 |
| --- | --- |
| 港区多船采集 | HMR-USV → Role14 Port → E2 - S02 Dense Harbor Collection |
| 其他水域 | HMR-USV → Scene Dataset → Maritime V1.2 |
| 已有航次质量复核 | [E3-A](Tools/role14_e3a.py)，先在 [航次配置](Configs/role14_e3a.json) 中填写本地 Mission ID，E3-B 的 audit 路径也需指向本地审核结果，新采航次不会自动加入 |
| 角色样本与复核 | [关键帧](Tools/role14_keyframes.py) → [D3 问答](Tools/role14_d3.py) → [D4 事件](Tools/role14_d4.py) → [D5 人工复核](Tools/role14_d5.py) |
| 检查数据路径、旧航行预设、Maritime V1、P2d-R | HMR-USV → Advanced |

**历史预设**　在 Advanced → Next Play Mode 中选择并应用后，下次普通播放才会加载。需要恢复普通搜索时选择 Baseline。旧版独立批处理与历史验收脚本已移出日常工程。保留的 stage2_qa、benchmark_split 等模块仍参与当前数据构建。

## 主工程与 F1 单航次审查

本地开发统一使用包含此 README 的 HMR-USV 仓库。旧工程仅供历史查阅。以当前工作树中的脚本、配置及航次 Provenance 对照版本，不能用 Git 提交号代替未提交内容。使用 Unity 时打开本仓库的 MainOcean。当前 S02 角色采集菜单为 **HMR-USV → Role14 Port → E3-C - S02 Role Capture**。离线复核不用打开 Unity。

在项目根目录运行以下命令，将占位符替换为完整 Mission ID。使用现有 E3 Python 环境，需 Python 3.11、NumPy、SciPy、Pillow、scikit-image 和 jsonschema。

```powershell
python -B Tools/role14_scene_audit.py <Mission_ID> --scenario S02
```

[单航次审查入口](Tools/role14_scene_audit.py) 与 [水域几何计算](Tools/role14_waterway.py) 共用 hmr_storage。路径取自 [storage.json](Configs/storage.json)，环境变量 HMR_USV_STORAGE 可指定其他绝对配置文件。只读 raw/MaritimeV12/场景号/Mission_ID。每次写入 experiments/SceneAudit/唯一编号，控制台打印结果位置。打开 index.html，点击比例图查看 map.svg，statistics.json 含逐艇明细，SHA256SUMS 为校验清单。不会自动加入 E3-A、角色样本或训练集。

- 只检查明确指定的完整 Role14 采集航次。支持指定 S01–S10，实际须具备完整传感器、地图、规划、交通、任务与实例日志。沿用 Archive 的身份、时序和消息权限检查。无图 Demo、未完成、Oracle 干预或不满足协议的航次不纳入本报告，原始记录保留。E3-C 额外核对角色动作与 RGB。
- 水域按碰撞矩形并集和规划器单次膨胀估算。可达面积不保证弯道动态安全。低速阈值为 0.1 m/s，按仿真步统计。最后一段低速若直到窗口结束，恢复情况记为未知。
- 实例真值只用于离线可见性、视角与关联。首次可见和实际任务上报分别统计，状态广播不计交接。只核对文件存在、索引与关联，不代表图像清晰度或人工批准。未发生的动态对照不从旧版静态规划推断。

## F2-R 搜索退让后的原航段回归

原有 F2 入口和离线命令不变。连续搜索角色首次受控倒车时记下当前参考航段、切向和进度。每次候选重新检查地图及交通，偏好按配置指定的一侧退让。安全时以本艇原有转场巡航速度为上限尝试分档回归，受转弯、加速度和末段制动限制。决策记录里的 Rejoining 表示正在尝试回归。达到退让前进度和横向、航向容差后解除回归控制，改道成功后清除旧参考。其他角色的常规航行策略不变。

查看报告中的“搜索艇 · 原航段回归”。使用第一次退让前的已接受航线，逐步投影实测位置，遇到换段就停止复核。连续 100 步向前并接近原目标，同时达到原进度、偏离不超过 waypointTolerance、航向误差不超过 waypointTolerance / minLookahead 弧度，才报告确认时间。此为本工程诊断口径。未观察到满足条件的连续窗口则保留为未证实。

## F2-R 港口等待位置与退让复核

沿用下方 F2 菜单和采集配置。连续角色航段在全向 Ideal 观测、非 S04、未到终点时，如果原候选全部不可行，使用同一控制器评估直退或带转角退让。负的 speedLimit 表示有向倒车指令，限速为本艇最大航速的 60%，沿用原加速度、转弯和船体安全约束。YieldBack 预测包含停车，Withdraw 只在当前预测时域内移动，不能证明最终安全停泊。原联锁独立保留，未通过检查的退让不会发出。NoSafeRollout 表示无安全候选，即使采集跑满也要复核。StartBlocked 的 detail 区分 StaticChartAtStart 和 PredictedTrafficAtStart。

在工程根目录使用 `python -B Tools/role14_f2.py <已完成的32秒ID> <本次60秒ID> --before <上次同预算60秒ID>`。上次可以是中断航次。工具比对共同时间段交通，关联任务记录、实际速度和产生该状态的上一决策。沿艇首负向位移单列，倒车不算恢复。以原记录中同一航段的 station_m 核对退让进度，退到起点以外投影保持 0。输出位于配置的 experiments/SceneAudit 新目录，不修改原始数据。仅验证一个港口条件，不用于算法性能声明。

## F2 连续航行与等待恢复专项检查

- **Unity 短测**　在干净的 MainOcean 编辑状态下，选择 HMR-USV → Role14 Port → F2 - S02 Recovery 60s（Ctrl+Shift+F8）。沿用 E3-C 密集港口与三艇全速率采集，仅切换到 recovery60 窗口。该操作实际产生新航次。默认 E3-C 与 survey 仍为 32 秒。
- **独立控制器检查**　HMR-USV → Advanced → F2 - Hold and release check（Ctrl+Shift+F9），在编辑状态执行。模拟同伴先占据前方、2 秒后开始远离，检查安全等待、解除指令与持续运动。成功时 Console 输出 F2_RELEASE_OK。此检查不采集数据，不能代替真实港口会遇结果。
- **离线配对**　在项目根目录执行 `python -B Tools/role14_f2.py <原始MissionID> <延时MissionID>`，替换两个占位符。要求同配置 S02，原窗口已完成，延时航次至少覆盖原窗口且已有完整诊断日志。脚本对照原窗口航迹、外部交通与避碰决策。按 0.1 m/s 判断低速，恢复参考为连续 2 秒速度至少 0.5 m/s 且净位移至少 1 米。这是复核口径，不改变控制器。诊断报告只写 experiments/SceneAudit 的新目录。失败或联锁中止样本仅供故障分析，不能通过此入口进入角色数据集。

## 快速启动

1. 用 Unity Hub 添加解压或克隆后的项目根目录。使用 **Unity 6000.3.23f1**，保留 Built-in 渲染管线。
2. 首次运行前检查 [Configs/storage.json](Configs/storage.json)。请按本机情况指定工程外可写的绝对目录。Demo 也会记录导航及任务日志。
3. 打开 [MainOcean](Assets/Scenes/MainOcean.unity)，等待资源导入和编译完成。通过 **HMR-USV → Role14 Port → Demo** 启动 S02 商业港口短任务。
4. **Collection** 单全景显示并独立采集三路艇载图像。**Debug** 支持切换相机和检查标注。普通播放使用编辑器上次选中的场景配置。

| 默认角色 | 观测与任务 | 相机采样 |
| --- | --- | --- |
| USV_01 · environment_search | 区域巡查、候选上报与重搜 | 960 × 540 · 2 Hz |
| USV_02 · target_recognition | 候选接近、视角调整与识别证据 | 1920 × 1080 · 1 Hz |
| USV_03 · target_tracking | 连续观测、本地关联、交接与重捕获 | 800 × 450 · 5 Hz |

## 早期 Role14 快照的验证范围

本快照包含 Demo 帧率限制、交接权限修复及接近阶段转向修复。在 Windows 的 Unity DX11 后台环境中，S02 Demo 完成 32 秒任务，收到交接确认。Demo 默认不保存 RGB。完整 Collection 性能、像素对齐及编辑器显示效果仍需在目标设备验证。

角色使用模拟传感器和规则估计。安全联锁可使用仿真真值，独立于模型推理输入。本仓库不包含训练权重、原始航次、正式数据集或本机实验报告。依赖历史航次的离线检查需要另行提供数据。

## 文档

- [数据路径](STORAGE.md) · [S02 使用说明](Docs/Role14/PORT_COLLECTION.md)
- [角色边界](Docs/Role14/ROLE_BOUNDARY_MATRIX.md) · [通信协议](Docs/Role14/COMMUNICATION_PROTOCOL.md) · [数据构建](Docs/Role14/ROLE_DATASET_CONSTRUCTION.md)
- [第三方素材及修改说明](ExternalAssets/LICENSES/SOURCES.md) · [Maritime V1.2 素材来源](ExternalAssets/LICENSES/MaritimeV12/sources.json)

第三方代码和素材保留其原始许可证及归属。此快照未为项目原创代码另行指定开源许可。

## Role14 数据质量专项

在仓库根目录执行 `python Tools/role14_review.py`，打开 [本机审核页](http://127.0.0.1:8765/)。先阅读[资产复核说明](Docs/Role14/Quality/ASSET_REVIEW_GUIDE.md)和[图像抽样说明](Docs/Role14/Quality/IMAGE_REVIEW_GUIDE.md)。不要把审核预览计入正式 RGB。

原有预设继续生效。Maritime V1.2 启用角色任务时可额外指定 `-hmrDuration Recognition`。可用 SmokeTest、Recognition、Search、Tracking、Handoff、IntegratedMission 和 LongDuration。批处理单条配置可选 duration_profile。没有显式选择时不自动延长任务。

查看[专项报告](Docs/Role14/Quality/Role14-Quality-Report.html)、[联锁和真值审查](Docs/Role14/Quality/ORACLE_DEPENDENCY_AUDIT.md)及[中文监督构建流程](Docs/Role14/Quality/LANGUAGE_SPLIT_PROTOCOL.md)。预览导出使用 `python Tools/role14_language.py SOURCE_RELEASE NEW_OUTPUT --preview`。该版本未完成 Unity 实采验收。
