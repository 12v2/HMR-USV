## 逻辑分布式消息


    USV_01  ↔  USV_02
       ↖↘      ↙↗
          USV_03

RoleChannel 在单进程内沿用每艇 PeerJournal。每秒各发给两名同伴一次 PEER_STATUS，内容仅 rgb_count。按采样计数生成，不转发图像。60 ms 固定延迟、0–40 ms 抖动、4096 载荷字节/s，过期 1500 ms，默认无丢包。断连区间按创建 tick 判断。queued 是排队，按 ID 关联接收，截止未收到不能算成功。creation、send、receive、available 分离，接收时刻上取整到可用 tick。在线记录最新有效收件数，离线可含多条未过期消息。状态无父消息。无永久主节点或岸基决策。真实无线设备、候选协商和跨艇跟踪未接入。算法估计、规则估计、人工标注、脚本 Oracle 和真值均未授权发送。旧交接日志按 Oracle 隔离。