## 划分与审核


role_build.json 声明 pairs、replays、linked_events 中事件组到 Mission 数组的映射。先将同航次、同种子、同布局签名、同实例、配对和声明事件做传递合并。共享船型不强制合并。当前 mission 和 layout 模式均执行保守布局保护。每次构建内部共享 split_registry.json，独立版本间不自动协调，扩容须冻结已有注册表或重新审计。不能保证识别未登记的近似回放。

可声明 environment、asset、motion、camera 和 scenario 的留出值，同组混杂直接拒绝。首个普通组只进入 train。本次只有一个布局组，无 val/test/ood_test。未调阈值或做泛化试验。

按艇对应角色记 recorded → structurally_valid → label_validated → benchmark_approved。仅前两级自动产生，后两级需独立复核，未接通旧版正式签发工具。失败航次留在原处，构建入口对不完整报告报错。