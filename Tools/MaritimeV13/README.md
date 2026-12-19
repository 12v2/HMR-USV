# HMR-USV · Maritime V1.3 离线数据整理

**当前存储入口**　见 [统一存储说明](../../STORAGE.md)。从工程根目录运行 python -B Tools/hmr_storage.py 查看有效配置。@raw、@datasets、@roles 和 @experiments 对应各存储分区。PowerShell 中请给这些参数加引号。

打开 [统一存储说明](../../STORAGE.md) 查看分区及人工复核入口。无需启动 Unity。冻结版数据的 HTML 报告仅作历史留档。

## 1. 目录和读取约定

使用 python -B Tools/hmr_storage.py version:V1.3 查询版本根目录 ds，使用 python -B Tools/hmr_storage.py raw 查询原始根目录。原图、掩码、轨迹、场景、标定和真值引用相对原始根目录解析。frames_ref 和 temporal_ref 相对 ds 解析。各 JSONL 文件是 UTF-8，每行一个对象。以同一航次、艇、传感器、原 Frame ID 定位帧，跨艇按 Mission、simulation_tick、target_id 与 instance_id 关联。单个 DYN 编号会在其他航次复用。

- MissionMetadata 记录角色以外的实验配置、布局种子、环境和源路径。Quality 含选入及排除依据、源 SHA-256 清单、时序与各维度统计、两次复现记录和两次未登记航次的独立检查。
- TemporalDataset/sequences.jsonl 每行对应一个完整的艇载视频流。依次读取 frames_ref 的每一行，保留同一传感器的全部原帧、各目标三维位置和姿态、能见状态、框、掩码、内外参、事件。成像周期由 tick_stride 指示，时刻由原 UTC 和 50 Hz 仿真时钟关联。各艇的同号帧未必同时。没有新增视频转码。
- Keyframes/frames.jsonl 为一帧一行，可多标签。keyframe_tags 的值为命中该标签的目标 ID 数组。纯环境标签的数组为空。selection 列出真实入选原因，含周期、事件锚点和角色变化。时间锚点可以没有 K 标签。reasons 也保存候选条件。投影面积为 0 表示 no_projection，不算完全遮挡。partial 表示可见像素介于 0 和投影像素之间，K07 还要求损失至少 20%。K14 仅为亮斑候选。
- EnvironmentSearchDataset/samples.jsonl 每关键帧一条，监督覆盖、搜索方向、首次发现、远距小目标和可见集合。覆盖来自 V1.2 原始视锥网格。
- TargetRecognitionDataset/samples.jsonl 每张保留图像的每个可见目标一条，监督类别、尺寸、方位、距离、遮挡和同视觉类实例。区分 simulator_type、visual_class、人工细分类。无目标的识别关键帧仍留在 Keyframes。
- TargetTrackingDataset/keyframes.jsonl 记录跟踪锚点。sequences.jsonl 每个航次的每个实例一条，按 frames_ref 顺序取 labels[target_id]，包括不可见时段。序列的 event_ids 包含全序列事件，按 target_id、other_target_id 或场景范围过滤。轨迹位置单位为米，姿态为四元数 xyzw，航向为度。不要只读取关键帧。
- Events 包含九个目录，起止帧均包括在内。连续区间按本艇相机时钟分组。场景或区域事件没有单一目标，target_id 为 null。跨艇区间用 observer_ranges 记录各艇边界，仅取共同采样时刻。对未落在本艇采样时刻的源交互，保留 source_tick 和向后匹配到首个曝光的误差。交叉是两条已记录轨迹线段在 XZ 平面相交且通过时差在阈值内，不代表碰撞。转向和变速事件按每艇时钟单独计算，可含不可见目标，关键帧中的 K05/K06 只作用于可见目标。
- MultiViewCorrespondenceDataset/observations.jsonl 是精确同刻两艇或三艇观测。role_chains.jsonl 是严格按发现、识别、跟踪先后排序的原 V1.2 角色链。两者都含图像、参数、几何、原时间、原帧号和目标身份。
- SplitMetadata 只提供约束。按完整航次、相同场景、布局种子或实例的传递关系绑定，partition 始终为空。

**数据使用边界**　只有通过原 input_policy.py 验证的 inputs 是本地当前 RGB 观测。外层记录、筛选依据、监督、真值、未来时段、跨艇观测和复核反馈限离线标注与分析使用。关键帧选择本身依赖离线标注，不能当作在线触发器。

## 2. 人工复核

从工程根目录运行 python -B Tools/MaritimeV13/annotation_workspace.py 打开本机复核工作区，按场景、艇、标签和长短航次筛选。原图在磁盘，页面仅引用，自动框可关闭。每个目标需独立填写类别、细分类、属性、可见性、遮挡、截断和行为，并判断环境类别、天气、光照、清晰度及风险。写明复核人，无法确定时选择或填写“未知”。自动建议不会预填人工字段。

“保存并继续”只暂存草稿，点击“归档到标注目录”完成校验并保存到 @annotations/V1.3/Submissions。以内容摘要命名，重复提交不会覆盖旧内容。直接打开工作区 HTML 仅供预览。可通过下面的命令导入已有人工复核 JSONL。

```powershell

python -B Tools/MaritimeV13/manual.py --submission $absoluteReviewFile --archive
```

## 3. 校验和重复执行

本次环境为 Python 3.11.5、NumPy 1.23.5、Pillow 10.2.0、jsonschema 4.17.3。沿用原工程 Tools/input_policy.py 和 stage2_qa.py。Node 只用于页面逻辑测试。进入原工程根目录后，以下命令对发布目录只读。

```powershell
$tools = '.\Tools\MaritimeV13'
$ds = python -B Tools/hmr_storage.py version:V1.3
python -B "$tools/test_v13.py"
node "$tools/test_review.js" "$ds/ManualReview/Review.html"
python -B "$tools/verify.py" $ds
python -B "$tools/integrity.py" $ds --include-raw
```

历史包完整性通过原清单核验。工具路径逻辑更新后，新构建的清单、路径和工具摘要会变化。下面只展示未来新版本如何使用独立目录。使用当前冻结源清单时，新版本仍使用同一批航次。若更换输入，应先用 audit.py 生成新清单。只有主动运行下列命令才会生成新版本。

~~~powershell
$raw = python -B Tools/hmr_storage.py raw
$id = "Review_" + [Guid]::NewGuid().ToString("N")
$cache = Join-Path (python -B Tools/hmr_storage.py experiments) "Cache/$id"
$out = Join-Path (python -B Tools/hmr_storage.py datasets) $id
$index = "$ds/Quality"
python -B "$tools/features.py" $raw $index $cache
if ($LASTEXITCODE) { throw '特征提取失败' }
python -B "$tools/datasets.py" $raw $index $cache $out --version $id
if ($LASTEXITCODE) { throw '构建失败' }
python -B "$tools/verify.py" $out --save
~~~

新角色入口同步保存在 @roles/<版本>。请先核验再切换活动版本。未产生人工确认或新集合划分。
