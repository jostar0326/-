# GitHub 仓库描述 / About

## 仓库简短描述（About，建议直接复制）

中文：
> 怪物猎人崛起/曙光外观 MOD 的模型、MDF 材质与贴图预览编辑器。支持 Android 离线 App 和本地网页版，可导入 mesh/mdf2/zip/pak，实时预览并导出修改后的 mod。

English:
> Fan-made Monster Hunter Rise / Sunbreak mod model, MDF material & texture preview editor. Android offline app + local web UI. Import mesh/mdf2/zip/pak, preview PBR/Toon/electroplating, edit materials and export mods.

## 一行简介 / Tagline

- 中文：怪物猎人崛起 MOD 的浏览器模型工坊
- English: A browser-based model & material workbench for Monster Hunter Rise mods

## Topics

`monster-hunter-rise`, `mhrise`, `sunbreak`, `modding`, `threejs`, `mdf2`, `webgl`, `android`, `python`, `model-viewer`, `game-modding`

## Release 标题

`MHRise 模型工坊 v3.5.2`

## Release 说明（可直接粘贴）

```markdown
# MHRise 模型工坊 v3.5.2

MHRise / Sunbreak 外观 MOD 的模型、MDF 材质与贴图预览编辑器。

## 下载
- Android 离线 APK：见下方 Assets（`MHRise模型工坊-v3.5.2.apk`）

## 功能
- 导入 `.mesh` + `.mdf2`、散件 zip、含 pak 的 mod zip
- 多模型/多贴图配对，pak 贴图按路径哈希绑定
- 实时 Three.js 预览：PBR、环境反射、NRMR 法线、基础贴图/反射层独立控制
- 材质层排序/隐藏/改绑、MDF 属性滑块、恢复默认、多贴图槽切换
- 卡通渲染（Toon 色阶、描边）和电镀参数
- 骨骼 JSON 应用（预览比例修正）
- 导出标准 mesh/mdf zip 或卡通描边包
- 内置雷狼龙本体贴图回退，修复部分随从/武器 mod 缺贴图问题
- 修复多 viscon 组模型只显示第一组的问题（例如帝皇铠甲只显示胸甲）
- 导入时按 MDF 自带金属度/反射参数自动启用反射预览
- 多套全身甲变体不再默认合并重叠，导出保留原始 pl279 资源文件名

## 说明
- 本工具为粉丝项目，与 Capcom 无关；游戏资源版权归 Capcom 所有。
- 预览不是完整 RE Engine 着色器，mod 自定义 Shader/动画/物理可能无法完全还原。
- 导出为 zip，请自行放回 mod 目录/启动器。
- 网页版运行：`pip install -r requirements.txt && python3 server.py`，打开 `http://localhost:8765/`。
```

## 短描述备选（更短）

- `MHRise 外观 MOD 模型/MDF/贴图编辑器（Android + Web）`
- `预览并编辑 MHRise 模型材质，支持 pak、PBR、卡通和电镀`
- `Monster Hunter Rise mod model & material viewer/editor with Android app and local web UI`
