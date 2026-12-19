# 中文指令与划分

模板源见 [role14_templates.py](../../../Tools/role14_templates.py)，编辑后运行该程序刷新 [注册表](../../../Configs/Instructions/INSTRUCTION_TEMPLATE_REGISTRY.json) 和 [答案契约](../../../Schemas/Role14/VLM_SUPERVISION_SCHEMA.json)。任务定义与答案格式一一绑定。中文五个表达族，前四个常规，第五个保留。用种子、基础样本和模板 ID 确定顺序。校验器检查重复、保留族近似和 Schema。自然语言等价性仍需人工抽查。

```sh
python Tools/role14_language.py SOURCE_RELEASE NEW_OUTPUT --preview
```

输出目录必须不存在。preview 仅供审查。默认每项任务选一个模板，--variants 2 至 4 可离线扩展常规模板。--language-ood 仅改变 test 和 ood_test 的表达。原 test 配常规模板为 ID，原 test 配保留模板为语言 OOD，原 ood_test 配常规模板为视觉 OOD，原 ood_test 配保留模板为联合 OOD。未重新划分或执行评测。Mixed 只引用训练来源，不计新增视觉数据。

Release.checked 按原始组和航次读取，跨集合重复媒体哈希或事件会中止导出。导出失败时保留残件，只有生成最终统计文件才算导出结束。为重写运行使用新目录。独立视觉窗口按有序图片哈希序列统计，独立图片按文件 SHA-256 统计。改写量、任务量和事件引用量分开计算。属性率按有资格统计的实例出现次数计算。字符串长度按字符统计，不估算模型 Token。

未来调用 role14_language.inference(派生记录, 对应原始行, 已验证归档) 重建输入。禁止直接传整行。历史秒数取真实帧时间差，预测秒数取监督时距。图像方向与世界位移分别标注坐标和单位。累计搜索仅对从首帧开始的窗口生成。跟踪要求窗口中仅一个可见身份，协同要求有效消息。缺证据可跳过任务。通用响应中的 abstain 表示拒识，unavailable 表示无法给出结论。消息集合题只验证读懂收件，不评价决策能力。历次未审核发布需要重新离线派生以取得新增证据字段。
