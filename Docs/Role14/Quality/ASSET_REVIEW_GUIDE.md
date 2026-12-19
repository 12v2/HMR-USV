# Role14 资产审核

在仓库根目录使用现有 Python 环境。审核页需要 Flask 3、Pillow、NumPy 和 jsonschema 4，另沿用项目已有 Python 依赖。首次使用先确认现有存储配置的注释区可写。无需导入 Unity。

```sh
python Tools/role14_review.py
```

在同一台机器打开 [127.0.0.1:8765](http://127.0.0.1:8765/)。程序仅监听本机，不要代理到公网。按个人审核 ID 区分意见，浏览器保留上次位置。只在可信单用户环境使用，审核 ID 不提供身份认证。

1. 用分类筛选或勾选冲突。六个视图显示模型局部轴向，需另核安装朝向。下方给出原始结构、引用它的 Prefab、共用关系与相似候选。灰色 WAM-V 预览不表示船体颜色。DriftingWaste 是程序组合，需在实景帧核对。
2. 区分用途与外观。Rescue 的用途不能仅由充气艇外形推出。优先检查 PatrolBoat、SpeedBoat、CrewTransfer、BulkCargo、ContainerShip、WorkBoat、Tug、WaterTaxi、HarborService 与 Rescue。再审其余船型及漂浮物。完整列表见 [注册表](../../../Configs/asset_semantic_registry.json)。
3. 填写能由几何和图像支持的类别、颜色与结构。visible_attributes 用英文逗号分隔字段名，如 hull_color,cabin,mast。unknown 表示未知，not_applicable 表示不适用。只有审核通过且无冲突才能勾选训练或评测许可，两项分别管理。
4. 保存后可撤销，历史保留在统一注释区 Role14/reviews.sqlite。旧值、新值、审核人和 UTC 时间均写入日志。撤销也是一次记录。审核者意见不一致时不生成细粒度肯定答案。修改意见后用新名称重新构建派生数据。

[盘点程序](../../../Tools/role14_inventory.py) 从 MaritimeV12/library.json、assets.json、object_catalog.json、实际资源和 Prefab 提取引用，核对 SHA-256。各轴按包围盒归一，顶点量化到十万分之一，面内及面间排序。旋转、重拓扑和变换后的网格可能仍需人工核对。三视图 32×32 轮廓交并比 ≥0.78 仅提示相似。程序读取现有调色板并离线正投影，缓存键为内容哈希，未模拟 Unity 着色或海面。不要把 previews 用作训练图像。重新盘点只重建基础清单，人工记录单独保存。
