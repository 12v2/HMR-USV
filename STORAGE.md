# HMR-USV 统一存储

Unity 工程留在原位置。日常只维护工程内 [Configs/storage.json](Configs/storage.json)。根目录当前为 `E:\HMR_USV`。所有命令从 Unity 工程根目录执行。查看配置和校验时无需进入 Play Mode。

| 配置键 | 目录 | 用途 |
|---|---|---|
| raw | 02_Raw_Data | 航次、三艇传感器、图像、轨迹、真值和原始日志 |
| datasets | 03_Dataset | V1、V1.2 的既有审核资料，V1.3 冻结包及未来版本 |
| roles | 04_Role_Datasets | V1、V1.2、V1.3 的三个角色入口，另有 Phase2 旧协议和 Validation |
| annotations | 05_Annotations | 人工复核工作区、校验规则和独立提交 |
| experiments | 06_Experiments | 批次、实验输出、审核结果、报告和临时特征 |
| models | 07_Models | Weights 与 Checkpoints 预留目录 |

任务 JSON 以 `@raw` 或 `@raw/Validation/批次类别/Raw` 指定原始数据位置。Unity 全局路径解析器按当前配置展开，MissionRunner 只允许写入该区域。编辑器中的 **HMR-USV → Storage → Check paths only** 只做路径解析。旧航次中保存的绝对路径是历史元数据。回放旧配置时，把副本的 collectionRoot 改为 @raw，原件不动。新航次保持原有 ID 和分流方式。原版最近一次任务副本仍可按既有机制更新，归档以 Mission 目录为准。

## 读取与检查

```powershell
python -B Tools/hmr_storage.py
$raw = python -B Tools/hmr_storage.py raw
$ds = python -B Tools/hmr_storage.py version:V1.3
$tracking = python -B Tools/hmr_storage.py role:target_tracking
python -B Tools/test_storage.py
python -B Tools/MaritimeV13/verify.py
python -B Tools/MaritimeV13/integrity.py --include-raw
```

```python
import sys
sys.path.insert(0, "Tools")
from hmr_storage import paths
from research_data import image_path, role_records, temporal_frames
store = paths()
sample = next(role_records("environment_search"))
print(image_path(sample))
track = next(role_records("target_tracking", sequences=True, include_supervision=True))
first = next(temporal_frames(track))
print(first["timestamp_utc"], image_path(first))
print(store.models / "Checkpoints")
```

V1.3 按原始版本读取监督信息、标定与时序。三个角色的独立入口使用原 JSONL 字节副本，temporal_ref 与 frames_ref 相对版本包根目录解析。未传 include_supervision 时仅返回受原信息访问规则约束的观测。旧 V1、V1.2 的角色归档是离线记录，请显式传入 version 和 include_supervision=True。V1.2 包含中断和安全联锁航次，不能按目录存在判定通过质量审核。不同版本的原始标识不重新编号。缺失的图像或引用应报错，不去旧盘寻找替代样本。

V1 与 V1.2 的版本目录保留原审核资料。MaritimeV1、MaritimeV12 目录链接指向原始区内的真实图像，不增加副本。V1.3 原包位于 `03_Dataset/V1.3/MaritimeV13`。根目录下的 CollectedData 是为冻结版相对引用保留的兼容链接。两个历史验证目录的 Raw 链接同样只指向原始区。请勿通过链接删除、改写文件或把链接当作额外数据统计。早期独立工程采集保存在 `@raw/ProjectLegacy`。历史报告和旧航次内嵌绝对路径按原字节保留，新工具从配置解析路径。

## 人工复核

运行 `python -B Tools/MaritimeV13/annotation_workspace.py`，仅在本机启动临时复核页面。填写后点“保存并继续”暂存，再点“归档到标注目录”。看到成功提示再关闭。关闭终端或按 Ctrl+C 结束本地服务。按提交文件的 SHA-256 命名，重复内容只核验，不覆盖。原有浏览器草稿不自动迁移。已有 JSONL 可用以下命令校验和归档。

```powershell
python -B Tools/MaritimeV13/manual.py --submission $absoluteReviewFile --archive
```

工作区位于 `05_Annotations/V1.3`，其 Review.html 直接打开时只供预览。人工结果写入 Submissions，不回填任务、Ground Truth 或历史统计。原发布包内 ManualReview 保留历史工具和自动建议。未下载模型，未配置自动训练任务。

## 更换根目录

1. 停止写入。保留旧目录，确认目标磁盘空间。使用新的空目录，保持六个分区的内部结构，按原文件 SHA-256 逐项核验。复制目录时保留相对链接，或跳过链接后在新位置重建，避免沿链接重复打包。
2. 将 storage.json 的 root 改为新位置。可以用环境变量 HMR_USV_STORAGE 指向另一份配置的绝对路径，Unity 和 Python 使用同一优先级。修改进程环境变量后重新打开编辑器。版本目录可通过 versions 添加，角色目录按版本名排列。应同时更新 roleVersion 和 annotationVersion 指向已经准备好的版本。
3. 运行 `python -B Tools/storage_layout.py --legacy-links` 补齐空目录及旧引用所需链接。若同名路径存在且目标不一致则停止。此命令不搬运历史数据。新版本首次创建标注工作区可使用 `python -B Tools/MaritimeV13/manual.py`，请勿覆盖已存在的工作区。
4. 重跑上面的只读测试并核对旧指纹。若目录或配置失效，恢复上次配置。不要重跑首次迁移脚本覆盖新位置。

初次迁移工具 storage_transfer.py 仅用于从工程原目录向空根目录复制。scan 先核对旧指纹和空间，copy 独占新建并同步核验，verify 再次读两端进行比对。迁移报告附有源与目标清单。工具不会自动移除历史文件。
