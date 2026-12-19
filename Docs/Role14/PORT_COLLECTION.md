# Role14 商业港口增量 1.4.1

## 启动

在原工程的 MainOcean 单场景、非播放、已保存状态下刷新脚本。选择 HMR-USV → Role14 Port → Collection。该菜单仅本次覆盖场景选择，使用 MaritimeV12 / S02 / survey。平常直接播放仍沿用原场景偏好。Demo 默认不保存 RGB 和掩膜，仍保留导航与日志，不能作为完整科研数据。Debug 可点 Map、01、02、03、Quad 和 Layers。全景仅供研究人员，图层不写入传感器图像。运行时固定首帧时钟，物理更新 50 Hz。

配置来自 Configs/storage.json、role14_port.json、roles.json、role_build.json 和 MaritimeV12 下对应场景。Collection 默认关闭连续全景保存，仍有一次 MainOcean.png。A 为 Baseline，保留旧显示和同步存储。B 为单全景加异步管线。支持异步回读的设备先请求完整 RGBA32 表面，再拷入有界缓冲区。PNG 可含 Alpha，旧版 RGB24 仍可读。掩膜使用同一次仿真状态下的原分辨率同步双渲染，编码允许后台执行。队列饱和时等待，失败显式记录。GameView.png 为对照菜单使用的屏幕证据，与训练图隔离。

## 最小验收

1. 一次点击 Compare A and B，在同一个已保存的 MainOcean 运行两个独立的 32 s 仿真窗口。请保持 Game 窗口可见，勿修改设置。A 若提前结束或未完成，不自动继续。保留失败目录。
2. 核对日志中的两个完整 Mission 目录名。到工程根目录运行下方命令，将两个占位符替换为实际目录名。仅显式指定的两个已关闭航次可参与核验。命令校验 A/B 场景、传感器、角色、目标、图片数量、时间、标定和掩膜，仅在新目录构建 B 的预览。没有 --derive 时不构建预览。无参数只读取历史样本生成审查报告。

```
python -B Tools/role14_port_report.py --pair <A目录名> <B目录名> --derive
```

3. 结果按 storage.json 分区。原始记录在 @raw/MaritimeV12/S02，预览在 @roles/Role14/S02_Port_时间，报告在 @experiments/Reports/Role14_Port_时间。旧数据不移动。性能数据来自 performance.json。观察帧间隔包括等待与渲染，不能标为独占主线程时间。首次帧前的场景引导不计，结束排空计时。A、B 同时改变了预览与保存实现，不可据此分配单项贡献。
4. Tools/role14_port_checks.py 为独立回归小样，依赖现有 S02_20261218 预览与对应旧航次。消息与框测试仅在内存或临时目录完成。

## 证据及权限

- 原始传感器仍分开写入。按 Mission、Scenario、USV、Role、Sensor、Frame 和 simulation_tick 关联。相机逐帧外参与目标标签取自采样瞬间。后续处理不以 PNG 文件完成时间配对。
- 每艇 TaskEvents.jsonl 中 measurement_tick 是匿名雷达来源时刻，simulation_tick 是角色决策时刻，rgb_tick 是最近一帧的采样时刻。无测量为 -1。5 Hz 本地雷达带噪，在距离和角域内关联。它不能代替真实相机检测器，不保证候选在图像可见。无 RGB 的 Demo 不参与派生。
- S 巡查与扫视。既有全局路线和避障控制保留。离线保存 visited_cells、几何覆盖、静态物体及动态目标有向包围盒近似遮挡后的覆盖。后者忽略海浪和网格细节。显示器 16×16 覆盖使用 role14_port.range，离线范围取 role_build.range_m，不能直接比较。真值可见和雷达上报分开。
- R 从合法请求开始，关联运动线索并尝试接近或调角。候选框来源 bearing_gate_unverified，只有图像同步且边界合法才裁剪。不填充未经确认的类型、颜色或结构。Oracle_R 是真值框裁剪。T 保持本地 ID，按观测进行位置外推关联，记录丢失和重搜请求。关联不保证真实身份，未来轨迹只位于监督层。
- 跨艇通过原有权限、带宽、有效期和队列投递。PEER_STATUS 只记录可用性，不能视为交接成功。候选、请求、反馈、跟踪、交接应答、丢失与重搜采用独立消息记录。任务数据通过 PortEvidence 下 task_chain.jsonl 和 role_windows.jsonl 复核。parent_message_id 与 correlation_id 区分直接父消息和共同任务。默认模型入口仍不返回任务答案。
- 普通角色协议 sensor_based 不接收全局实例、真值类别、未来轨迹。底层的 Oracle 安全拦截仍存在，会影响最终位置。不可当作纯自主结果。scripted_oracle 为隔离标记，普通加载器拒绝该归档。本轮没有新增强制交接脚本，也没有完成人工语义确认。
- 保留预览门禁与全局分组规则。单对照不强制填充独立测试集。本轮没有运行正式采集、训练或泛化实验。验收状态以带日期的报告和真实 Mission 为准。
