# Third-party notices / 第三方组件说明

本项目复用了以下第三方工具/库或数据，发布前请核对各自仓库的最新许可证：

- **RE-Mesh-Editor** — mesh/MDF 解析编辑模块（vendor/RE-Mesh-Editor）
- **mhrstudio / mhrs.tex** — pak/tex 处理工具（vendor/mhrstudio）
- **reasy_headless** — RSZ/MDF 解析辅助（vendor/reasy_headless）
- **rszmhrise.json** — 从 REasy 生成/导出的类型注册表（vendor/rszmhrise.json）
- **Three.js** — BSD/MIT 风格许可证，见 `docs/Three.js-LICENSE.txt`
- **texture2ddecoder** — 贴图解码 WASM/JS，用于 BC 贴图
- **Termux 便携 Python 运行时** — `android/assets/pyroot.zip` 内含的 Python 运行时及包，遵循各自许可证

游戏数据：
- `static/vanilla_tex/` 内含少量从游戏本体提取的雷狼龙 em057 贴图，用于仅带 mesh/mdf 的随从 mod 预览回退。
- 游戏模型/贴图原创版权属于 Capcom；本项目不提供游戏本体。请只在符合当地法律和平台规则的前提下分发此类资源。

如果不想在源码仓库中分发游戏资源，可删除 `static/vanilla_tex/`，并在需要时自行提供贴图文件；删除后仅影响雷狼龙 mod 的自动贴图回退。
