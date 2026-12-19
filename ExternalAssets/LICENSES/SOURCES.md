# MainOcean 外部素材

以下大小按下载的原始内容计算。文件使用固定提交，保留上游许可证。

| 素材 | 上游文件 | 字节 | 许可证 |
|---|---|---:|---|
| Crest Water 4.22.4 Built-in | `crest/Assets/Crest/Crest/` 核心目录、原版水面材质及 Unity 元数据 | 4,171,127（515 个文件） | MIT |
| VRX WAM-V | `WAM-V-Base.dae` | 911,707 | Apache-2.0 |
| VRX WAM-V | `WAM-V_Albedo.png` | 6,636,672 | Apache-2.0 |
| VRX WAM-V | `WAM-V_Metalness.png` | 240,962 | Apache-2.0 |
| VRX WAM-V | `WAM-V_Normal.png` | 5,036,763 | Apache-2.0 |
| VRX WAM-V | `WAM-V_Roughness.png` | 3,134,399 | Apache-2.0 |
| VRX WAM-V | `WamV.png` | 1,959,532 | Apache-2.0 |
| VRX | `LICENSE` | 10,175 | Apache-2.0 |

[Crest 源码和许可证](https://github.com/wave-harmonic/crest/tree/46b107a5163569801df2c39141336c5c7cfb4635) · [VRX WAM-V 模型和贴图](https://github.com/osrf/vrx/tree/7609d1bd90ce7edb29d040a082f949e8b089c864/vrx_urdf/wamv_description/models/WAM-V-Base/mesh) · [VRX 许可证](https://github.com/osrf/vrx/blob/7609d1bd90ce7edb29d040a082f949e8b089c864/LICENSE)

- Crest 使用原版材质、FFT 波面及网格生成。两处本地兼容补丁分别让有 GPU 的 Unity 批处理模式启用水面渲染，以及避免尚未生成网格时清理空数组。
- 原始 DAE 保存在 `ExternalAssets/VRX/`。`Tools/convert_wamv.py` 将原顶点、三角形、法线和 UV 转为 Unity 导入用的 OBJ，处理厘米单位、节点变换和坐标轴。WAM-V Unity 材质引用原版色彩和法线贴图。
- 天空使用 Unity 内置天空盒。场景和相机样本由 Unity 实际渲染。
