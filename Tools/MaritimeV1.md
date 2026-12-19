# HMR-USV 海事情境采集 · MaritimeV1.1

**当前存储入口**　见 [统一存储说明](../STORAGE.md)。从工程根目录运行 python -B Tools/hmr_storage.py 查看有效配置。@raw、@datasets、@roles 和 @experiments 对应各存储分区。PowerShell 中请给这些参数加引号。

## 在 Unity 6000.3.23f1 使用

1. 进入原项目，选择 HMR-USV → Open MainOcean。
2. 选择 HMR-USV → Scene Dataset → Maritime V1，选择 S01 至 S10，点击“选择并开始采集”。只选择配置时，下一次 Play 才会执行。窗口中的恢复键切回原始 mission。配置按工程目录记忆。
3. 等待 Console 显示任务结果再停止 Play。18 秒为仿真时间。每次同步渲染 RGB、逐实例掩码和轨迹可能需要更长的实际时间。点击停止会保留已录帧。
4. 查看 @raw\MaritimeV1\Sxx\Mission_*。历史 P1 场景编号与此目录各自独立。新采集不刷新旧的 Latest 副本。

在独立 Editor 进程上运行时使用原有 HmrUsv.MainOceanEditor.RunSmoke，添加 `-hmrSea S03 -hmrSeaBatch MyBatch`，可另给 `-hmrLayoutSeed 39501`。使用有图形设备的批处理，不加 -nographics 和 -quit。退出码 1 时检查本次 mission_report.json 和日志。不同种子会扰动指定设施与交通初态，不会重新设计整座港口。复现时同时指定场景、布局种子、各类噪声种子、相同的 JSON 与资源版本。GPU 渲染和 UTC 时间不保证逐字节相同。

## 可控配置

- Configs/MaritimeV1/Sxx.json 给出区域、地理描述、运行时长、三艇目标点、传感器、角色、光线和反射系数。region.y 表示北向 Z。物理 ID 匹配相机和目标点，role 从 roles.json 选择。可交换三个 role 后在下一航次生效。
- Layouts/Sxx.json 定义岸线、水道边界、天气、雾距、波浪权重、静态设施与可选扰动。开阔海域与外海风场不画虚构岸线。静态目标数量为零，实际目标数从 Traffic 读取。
- Traffic/Sxx.json 定义每个交通参与者的外观、用途、外接圆、尺寸、限速、加速度、转向率、航点、变速时刻和水流。未修改三艇导航参数和联锁阈值。HarborRoute 是环境船的有序让行行为，和无人艇控制分开。三艇仍使用 P2a–P2d-R 入口。
- object_catalog.json 区分设施几何、碰撞和语义。assets.json 与 ExternalAssets/LICENSES/MaritimeV1 保存 CC0 来源、导出信息和哈希。几何来自现成网格，预转换为小端字节，依次存放材质组数、每组 3 字节 RGB、顶点数和三角形顶点 XYZ float32。适配尺寸为仿真值。
- 原始 GPS 和 IMU 使用 mission.json 的独立频率与噪声。相机内参以像素为单位，逐帧记录在 GroundTruth/cameras.csv，挂载与世界姿态四元数均按 xyzw 排列。相机朝本地 +Z，图像坐标原点为左上。未标定物理镜头畸变或真实曝光响应。

## 数据用途与关联

原始资产、角色、动态、控制和传感器配置归档于航次。时间使用 UTC 与 50 Hz simulation_tick。RGB 帧号按艇从 1 起计，其他流有各自的编号。跨流按 mission_id、scenario_id、simulation_tick 或同刻 timestamp_utc 对齐，按 usv_id、sensor_id、frame_id 查每条流。role_id 通过 Task/role_assignment.jsonl 与执行记录关联。动态目标的 target_id 等于动态真值 object_id，跨航次引用须同时使用 Mission ID。

- USV_0*/RGB、GPS、IMU、Platform 保存原始输出。各艇 GroundTruth 独立保存理想运动及传感器值。Overview 仅用于审查。
- DynamicObstacleGroundTruth 每步记录所有动态、停泊、漂移实例。DynamicObstacleObservations 与 ObstacleTracks 是模拟接触传感器及估计轨迹。采集使用 Ideal 的已知接触身份和原有测量噪声。关联不能当成真实检测或重识别结果。
- TargetAnnotations/instances.jsonl 与 GroundTruth/visibility.csv 标注 Traffic 名单。bbox_xyxy 右下界不包含在内。没有可见像素时框数组为空。没有投影时 occlusion_ratio 为 -1。掩码红通道为独立投影，绿通道为深度测试后可见像素。雾效在几何测量时关闭，强雾下应另做可辨识度人工审核。场景中岸线、浮标、风机等静态设施见 GroundTruth/objects.jsonl，未提供这些设施的逐帧分割。
- TargetAnnotations/associations.jsonl 是独立评价关联。空 track_id 表示没有对应的已交付接触。RoleTasks/execution.jsonl 记录角色采集动作。RoleTasks 下的搜索、识别、跟踪标签和监督索引只用于离线标注，严禁回灌导航或直接作为模型输入。
- NavigationLogs、InteractionLogs、USVInteraction、ConflictGraph 分别记录状态、模拟接触与同刻可见、艇间风险和候选关系。shared_visibility 的 relation 是共同目标 ID，同行的 usv_id 与 other_id 是艇对。交通船冻结见 InteractionLogs/traffic.jsonl 的 simulator_interlock。无人艇真值联锁见 ShieldInterceptions 与 FailureEvaluation。
- 环境描述是结构化配置。巡逻任务外观标签为 motorboat，漂浮垃圾使用 debris_proxy。渔港船、停泊货轮和油轮也在 Traffic 名单中。风险为现有传感器计算标记。不存在人工核验自然语言或真实搜救人员标注。

## 独立复核与派生索引

在 Python 3.11 和现有 NumPy、Pillow 环境执行 `python Tools/maritime_review.py <已结束的航次目录> <独立输出父目录>`。两目录应在同一卷上。程序拒绝向原始航次写入，拒绝重用已存在的同名审查目录。输出为父目录下的 Mission ID 文件夹。用 `python Tools/test_maritime_review.py <存在可见和不可见记录的航次目录> <已生成的审查父目录>` 测试拒收逻辑。

quality.json 记录任务状态、复核状态、异常和 raw_ref 相对路径。完整性通过仅代表完成所列数据检查。对 status 为 invalid 的航次保留原件和原因，忽略任何部分派生结果。raw.sha256 的相对路径以原始航次为根。search.jsonl 为搜索帧，recognition.jsonl 为满足面积和截断等条件的单实例，tracking.jsonl 为出现至少两帧的目标时序，保留中间不可见记录。三个索引使用原始航次内相对引用，不复制图像。导航失败与采集完整性相互独立，未经人工复核的航次不得自动准入正式数据集。

