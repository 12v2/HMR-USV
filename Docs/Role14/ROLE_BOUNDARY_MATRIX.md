## 三角色职责与权限



|角色|采集行为|任务定义|输出|
|---|---|---|---|
|区域搜索|survey|scene_understanding、candidate_discovery、region_assessment、coverage_estimation、first_discovery、duplicate_discovery、blind_region_assessment、next_search_region、recognition_request、rediscovery|coverage、candidates|
|船舶识别|inspect|vessel_classification、attribute_recognition、candidate_verification、hard_negative_rejection、insufficient_evidence_rejection、target_confirmation、cross_view_verification、tracking_request|category、evidence、rejection|
|连续跟踪|follow|identity_continuity、motion_understanding、trajectory_estimation、occlusion_reasoning、target_loss、reacquisition、trajectory_prediction、cross_usv_handoff、handoff_failure|visibility、continuity、forecast|



|角色|本艇|接收类型上限|发送类型上限|
|---|---|---|---|
|environment_search|RGB、模拟 GPS/IMU、已采历史|PEER_STATUS、SEARCH_REGION_SUMMARY、RESEARCH_REQUEST、REACQUISITION_REQUEST、TRACKING_LOST|PEER_STATUS、SEARCH_REGION_SUMMARY、CANDIDATE_DISCOVERED、RECOGNITION_REQUEST|
|target_recognition|RGB、模拟 GPS/IMU、已采历史|PEER_STATUS、CANDIDATE_DISCOVERED、RECOGNITION_REQUEST、HANDOFF_REQUEST|PEER_STATUS、RECOGNITION_RESPONSE、TARGET_CONFIRMED、TARGET_REJECTED、TRACKING_REQUEST、HANDOFF_ACK、HANDOFF_FAILED|
|target_tracking|RGB、模拟 GPS/IMU、已采历史|PEER_STATUS、RECOGNITION_RESPONSE、TARGET_CONFIRMED、TARGET_REJECTED、TRACKING_REQUEST、TRACKING_UPDATE、HANDOFF_REQUEST、HANDOFF_ACK、HANDOFF_FAILED|PEER_STATUS、TRACKING_UPDATE、TRACKING_LOST、REACQUISITION_REQUEST、HANDOFF_REQUEST、HANDOFF_ACK、HANDOFF_FAILED、RESEARCH_REQUEST|


Configs/roles.json 定义职责。仅 PEER_STATUS 有在线载荷，其余默认关闭。所有角色保留定位、感知、导航、避障和通信能力。实际构建主任务为 region_assessment、vessel_classification、motion_understanding。专属输出属于离线监督。没有独立检测器或视觉跟踪器。