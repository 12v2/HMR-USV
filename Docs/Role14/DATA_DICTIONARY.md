## 字段、单位及数据目录


Configs/storage.json 解析 02_Raw_Data/MaritimeV12/S02。每个 Mission 对应一个 episode。场景版本见 EnvironmentMetadata/S02.json 的 revision，角色版本见 role_policy.json。schema_version 1.4 表示此增量协议。艇、分配、传感器、帧及 tick 联合定位。



|航次内路径|来源和用途|
|---|---|
|USV_*/RGB/frames.csv 和 PNG|本艇，左上原点像素。GroundTruth/cameras.csv 按艇、帧和 UTC 关联标定|
|USV_*/GPS、IMU|模拟测量，WGS84 度和米、四元数、rad/s 与 m/s²。理想序列单列在艇内 GroundTruth|
|USV_*/Platform、GroundTruth/actual_path.jsonl|世界 x、z 水平，y 向上，米、度、m/s。控制及评价专用|
|NavigationLogs、AvoidanceDecisions、ShieldInterceptions|控制、避障与联锁，不给模型|
|role_assignments.jsonl、USV_*/RoleEvents.jsonl|生效区间、角色行为、传感器帧号和收件数量。旧版从归档配置恢复静态分配|
|USV_*/Communication/messages.jsonl|带发送方和接收方时序的状态|
|TargetAnnotations、GroundTruth/Masks、TargetTrajectories/rgb_poses.jsonl|实例像素框及姿态速度，标签专用|
|RoleTasks、LongTermTracking、MultiViewCorrespondence|仿真真值派生的任务、事件和跨艇对应|
|Segments、Provenance、EnvironmentMetadata|分段耗时、托管内存、资源哈希、场景与光照。工作集报告 0 按 unavailable 处理|


归档 UTC 以 100 ns 精度无损乘 100 转 Unix ns。50 Hz 下每 tick 为 20,000,000 ns。本艇传感器默认在采样 tick 同步可用，历史档没有独立设备到达时钟。实例字段与航次共同定位真实目标，asset 为网格来源，visual_class 为仿真类别。



|样本|字段数|字段清单|
|---|---|---|
|通用顶层|17|decision_timestamp_ns、evaluation、input、mission_id、protocol_id、provenance、quality、role_assignment_id、role_id、sample_id、sample_type、scenario_id、schema_version、split、supervision、task_type、usv_id|
|S|28|blind_regions、candidate_local_id、coverage_basis、coverage_ratio、discovery_source、duplicate_report、effective_detection_coverage、first_discovery、first_report_timestamp、first_visible_timestamp、grid_resolution、missed_target、observed_cells、occlusion_aware_area、onboard_estimate、recognition_request、region_area、repeated_coverage_ratio、repeated_discovery、search_distance、search_duration、search_grid、search_region_boundary、search_region_id、task_transition、unobserved_cells、visible_targets、visited_cells|
|R|8|bbox_source、candidate_source、context_frame_ref、instances、sample_kind、target_crop_ref、target_pixel_area、vessel_category|
|T|14|estimated_motion_state、forecast_valid、frame_sequence、future_trajectory、handoff_request、handoff_response、identity_switch、local_track_id、lost_timestamp、prediction_horizon_ms、reacquisition_timestamp、timestamps_ns、track_continuity、visibility_sequence|


按主任务第一层标签键统计，空值表示没有来源。R 每实例另有距离、朝向、可见像素、框、掩膜、类别及未知属性。T 的 visibility_sequence 按真值目标分列历史、可见性变化、有效帧和可见占比。