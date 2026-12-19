# MainOcean 第二阶段采集

**当前存储入口**　见 [统一存储说明](STORAGE.md)。从工程根目录运行 python -B Tools/hmr_storage.py 查看有效配置。@raw、@datasets、@roles 和 @experiments 对应各存储分区。PowerShell 中请给这些参数加引号。

Unity 6000.3.23f1，Built-in 管线。打开 MainOcean，在 HMR-USV → Next Play Mode 选择 Baseline、Shared observation、Occlusion and reappearance 或 Handoff A/B/C，然后进入 Play Mode。编辑器按工程记住选择，批处理显式指定配置。Baseline 使用 mission.json 中的初始艇位、固定角色、相机和传感器；随机搜索布局现采用共同的位置与外观分布。

## 实验控制

Configs/handoff-A.json、handoff-B.json、handoff-C.json 保持物理艇和相机不变，search.trial.roleGroup 决定任务分派。搜索角色产生视觉报告，识别角色记录新获取与丢失，跟踪角色还记录持续更新。任务历史在各艇 Task/history.csv，角色及实际相机参数分别在 Task/role_assignment.csv、Task/camera_profile.csv。三艇保持原有运动模型，动态运动发生在目标实体上。

research.json 中 sunIntensity 和 waveWeight 控制照明与海况。mission 配置中 targetCount、目标与艇的相对起点、heading、speed、acceleration、turnRate、相机的安装姿态和 FOV 控制数量、初始距离、轨迹和视角。试验目标须提供稳定的 instanceId，航次内以 Target_01 等 ID 关联，跨航次按配置顺序对应。八个模式见 Configs/motion-test.json。直线与恒速可共享运动方程。crossing_motion、temporary_occlusion、reappearance 通过相对航线及真实遮挡物形成相应现象。requestedOcclusionRatio 调整遮挡物几何尺度，实际比例以逐帧测量为准。配置调整须重新验收。

## 标注与消息

GroundTruth/visibility.csv 每个 RGB 帧为每个目标写一行，包括无可见像素的负例。相机以原分辨率对目标临时使用不受光照影响的标记材质，分别渲染完整场景和隔离实例，保留深度测试；恢复材质、图层、相机和渲染目标后继续仿真。使用图层 31 做临时隔离，扩充场景时应保留该层。GroundTruth/Masks 的红通道是视野内参考轮廓，绿通道是场景中可见部分。bbox 为左上原点、右下开区间的像素框。visible_ratio 分母是画面内的参考像素，truncated 表示轮廓接触图像边缘。无可见像素时框为空；无参考像素时遮挡率为空。边界截断是光栅边缘估计，特殊透明材质和超出当前资产范围的场景应另行验证。

TargetTrajectories/poses.csv 读取实体变换和运动状态。审核阶段生成 GroundTruth/trajectory_visibility.csv，以相机和时间区分可见性；精确同步的轨迹样本有 matched_trajectory_frame。GT/lifecycle 的实际目录名为 GroundTruth。lifecycle_summary.json 提供首次可见、首次报告、丢失和重捕获时间。摄像机采样率不同时，同步共同观测指标仅使用相同仿真步。

消息为同一进程内即时送达的模拟视觉报告，发送与接收共享 message_id。载荷含报告编号与可见框中心。接收艇使用最近未消费报告执行简单关联，正确性由评测端比较 GT 身份。报告和角色行为使用渲染标签驱动的仿真基线。使用原图的学习模型应独立评测。固定色彩、目标位置和未来动作不作为模型字段。

## 批次、质量与发布

运行 python Tools/research_batch.py <Unity.exe> <工程目录> Configs/stage2_batch.json。示例把测试数据写入 @raw/Validation/Stage2Validation/Raw。各项可使用 missionProfile、researchProfile、嵌套配置覆盖、derivedRoot 和 approve_after_qa。默认只审核，明确启用批准后才可收录。批次结果位于 @experiments/Batches/<批次>/batch-report.json，各航次可查 trial_report.json。派生目录提供 batch_report.json、batch_summary.json、quality_disposition.json。

独立归档可通过 python Tools/stage2_qa.py <航次目录> 检查；加 --approve 执行通过检查后的批准。审核状态依次为 recorded、structurally_valid、label_validated、approved_for_dataset。审核涉及 RGB 实际解码、校准对齐、完整的帧×目标标注矩阵、逐像素轮廓与框、事件及归档指纹。自动审核只证明这些条件，论文发布前可另行人工抽检。无批准、旧版审核或字段缺失均不进入正式索引；已批准数据内容变化会导致发布失败。

python Tools/research_data.py <原始根目录> <派生根目录> 生成 Dataset-S/R/T。模型侧默认调用 load，只提供原图索引键和角色。history=True 和 messages=True 分别授权本艇截至采样时刻的历史与收件箱。评测器显式传 include_supervision=True 获取标定、目标真值、轨迹、艇状态、场景和实验快照的引用。数据路径相对于派生根目录；迁移时一起保留 Raw 与派生目录的相对结构，并在同一卷上发布。目录分离和字段白名单属于加载协议，实际训练环境应另行隔离原始真值目录。

同布局种子或同实例 ID 的航次通过连通分组进入同一集合；跨组域标签冲突会被拒绝。每次正式发布应冻结批次清单和分组。阶段验收集刻意复用种子与实例，不能直接用作三个独立统计样本组。

Tools/stage2_test.py 和 Tools/stage2_release_test.py 是针对独立测试档案的验收脚本，会重新审核并生成测试索引。仅在隔离验证目录运行。依赖 Python、Pillow 和 NumPy。
