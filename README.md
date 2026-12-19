# HMR-USV

**Role-Specialized Multimodal Data Collection for Heterogeneous Multi-USV Collaboration**

HMR-USV 是基于 Unity 的三艇海事仿真与科研数据采集工程。本次发布为 Role14 港口增量快照，包含 MainOcean、海事场景配置、船艇与港口资源、运动控制、传感器、真值记录和离线数据整理工具。

## 快速启动

1. 用 Unity Hub 添加解压或克隆后的项目根目录。使用 **Unity 6000.3.23f1**，保留 Built-in 渲染管线。
2. 首次运行前检查 [Configs/storage.json](Configs/storage.json)。默认写入 `E:/HMR_USV`，请按本机情况指定工程外可写的绝对目录。Demo 也会记录导航及任务日志。
3. 打开 [MainOcean](Assets/Scenes/MainOcean.unity)，等待资源导入和编译完成。通过 **HMR-USV → Role14 Port → Demo** 启动 S02 商业港口短任务。
4. **Collection** 单全景显示并独立采集三路艇载图像。**Debug** 支持切换相机和检查标注。普通播放使用编辑器上次选中的场景配置。

| 默认角色 | 观测与任务 | 相机采样 |
| --- | --- | --- |
| USV_01 · environment_search | 区域巡查、候选上报与重搜 | 960 × 540 · 2 Hz |
| USV_02 · target_recognition | 候选接近、视角调整与识别证据 | 1920 × 1080 · 1 Hz |
| USV_03 · target_tracking | 连续观测、本地关联、交接与重捕获 | 800 × 450 · 5 Hz |

## 当前验证范围

本快照包含 Demo 帧率限制、交接权限修复及接近阶段转向修复。在 Windows 的 Unity DX11 后台环境中，S02 Demo 完成 32 秒任务，收到交接确认。Demo 默认不保存 RGB。完整 Collection 性能、像素对齐及编辑器显示效果仍需在目标设备验证。

角色使用模拟传感器和规则估计。安全联锁可使用仿真真值，独立于模型推理输入。本仓库不包含训练权重、原始航次、正式数据集或本机实验报告。依赖历史航次的离线检查需要另行提供数据。

## 文档

- [工程说明](README-HMR-USV.md) · [数据路径](STORAGE.md) · [S02 使用说明](Docs/Role14/PORT_COLLECTION.md)
- [角色边界](Docs/Role14/ROLE_BOUNDARY_MATRIX.md) · [通信协议](Docs/Role14/COMMUNICATION_PROTOCOL.md) · [数据构建](Docs/Role14/ROLE_DATASET_CONSTRUCTION.md)
- [第三方素材及修改说明](ExternalAssets/LICENSES/SOURCES.md) · [Maritime V1.2 素材来源](ExternalAssets/LICENSES/MaritimeV12/sources.json)

第三方代码和素材保留其原始许可证及归属。此快照未为项目原创代码另行指定开源许可。

## Role14 数据质量专项

在仓库根目录执行 `python Tools/role14_review.py`，打开 [本机审核页](http://127.0.0.1:8765/)。先阅读[资产复核说明](Docs/Role14/Quality/ASSET_REVIEW_GUIDE.md)和[图像抽样说明](Docs/Role14/Quality/IMAGE_REVIEW_GUIDE.md)。不要把审核预览计入正式 RGB。

原有预设继续生效。Maritime V1.2 启用角色任务时可额外指定 `-hmrDuration Recognition`。可用 SmokeTest、Recognition、Search、Tracking、Handoff、IntegratedMission 和 LongDuration。批处理单条配置可选 duration_profile。没有显式选择时不自动延长任务。

查看[专项报告](Docs/Role14/Quality/Role14-Quality-Report.html)、[联锁和真值审查](Docs/Role14/Quality/ORACLE_DEPENDENCY_AUDIT.md)及[中文监督构建流程](Docs/Role14/Quality/LANGUAGE_SPLIT_PROTOCOL.md)。预览导出使用 `python Tools/role14_language.py SOURCE_RELEASE NEW_OUTPUT --preview`。该版本未完成 Unity 实采验收。
