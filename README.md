# MHRise 模型工坊 / MHRise Mod Studio

面向《怪物猎人 崛起 / 曙光》外观 MOD 的模型、MDF 材质与贴图预览编辑器。

- **Android 离线 App**：内置 Python 后端与 Three.js 前端，导入 `.mesh` / `.mdf2` / 含 pak 的 mod zip，实时预览并导出修改后的 zip。
- **本地 Web 版**：同一套前端 + Python 后端，浏览器打开 `http://localhost:8765/` 使用。
- 前端：Three.js；后端：纯 Python（numpy / Pillow / texture2ddecoder），解析复用 RE Mesh Editor、MHR Studio、REasy 等工具。

![preview](docs/preview.png)

## 功能

- 导入 `.mesh.2109148288` + `.mdf2.23`、散件 zip、pak mod（含 pak 的 zip 也能识别）
- 多部件合并、多模型/多贴图配对、pak 贴图哈希绑定
- 实时 PBR 预览、环境反射、NRMR 法线、基础贴图/反射层独立开关
- 材质层显示/隐藏/排序/改绑，MDF 属性滑块与恢复默认
- 多贴图槽位浏览与基础贴图切换、自发光贴图
- 卡通渲染（Toon 色阶、描边厚度、描边颜色）、电镀参数页
- 骨骼 JSON 选择与应用（预览比例修正）
- 导出标准 mesh/mdf zip，或带反向描边外壳的卡通包
- Android WebView 壳 + 离线 Python 运行时，不联网即可使用

## 下载 App

最新 APK 在 Releases 中（或本仓库 `release/` 目录下的 v3.5.2 APK）。

Android 版首次启动会解压内置便携 Python 运行时（约 10–30 秒），之后导入模型即可使用；导出的文件在系统下载目录。

## 网页版运行

环境：Python 3.10+；需要 `numpy`、`Pillow`、`texture2ddecoder`。

```bash
pip install -r requirements.txt
python3 server.py
# 打开 http://localhost:8765/
```

改端口：

```bash
MODSTUDIO_PORT=8766 python3 server.py
```

Windows 可双击 `start_web.bat`；Linux/macOS 用 `./start.sh`。

## 从源码构建 APK

仓库已包含：

- `android/`：Java 壳源码、stub、启动页、打包脚本
- `android/assets/pyroot.zip`：预构建的便携 Python 3.14 + 后端运行时（直接打包进 APK）
- `static/`：前端源码与已构建的 `bundle.js`
- `vendor/`：后端解析依赖（RE Mesh Editor、mhrstudio、reasy_headless、rszmhrise.json）

```bash
cd android
python3 tools/pack.py ../dist/MHRise-Mod-Studio-unsigned.apk
```

`pack.py` 需要 Java 21（`java` / `javac` 在 PATH 中；可用 `JAVA_HOME`/`JAVAC` 环境变量指定）和 `android/tools/r8.jar`。输出是未签名 APK，使用自己的 keystore 签名：

```bash
zipalign -p -f 4 MHRise-Mod-Studio-unsigned.apk MHRise-Mod-Studio-aligned.apk
apksigner sign --ks your-release.jks --ks-pass pass:YOUR_PASS \
  --key-pass pass:YOUR_KEY_PASS --ks-key-alias your-alias \
  --out MHRise-Mod-Studio.apk MHRise-Mod-Studio-aligned.apk
```

**不要提交签名 keystore 或密码。** 仓库不包含原开发者的签名证书。

如需重新生成 `pyroot.zip`：需要 Termux Python 3.14 前缀目录，设置 `TERMUX_PREFIX` 和 `APPSTAGE` 后运行 `python3 tools/build_pyroot.py`。日常构建直接使用仓库里的预构建 `pyroot.zip` 即可。

## 前端开发

```bash
npm install
npm run build
```

修改 `static/app.js` 后重新打包 `static/bundle.js`。已提交的 `bundle.js` 可直接用于发布。

## 目录

- `server.py`：本地 HTTP 服务、导入/导出/材质/卡通/骨骼/贴图回退
- `static/`：网页前端与 Three.js 资源
- `assets/`：示例模型与描边 dummy 材质
- `vendor/`：后端 Python 解析库
- `android/`：离线 APK 工程
- `scripts/`：网页版打包、APK 构建/签名辅助脚本
- `release/`：当前版本 APK
- `THIRD_PARTY_NOTICES.md`：第三方组件说明

## 已知限制

- 预览不是完整的 RE Engine 着色器：Mod 自定义 Shader、毛发/位移/顶点动画等效果只能近似或忽略。
- 不同 mod 的贴图/材质/骨骼兼容性仍在迭代；预览结果与游戏内可能因 Shader、光照、动画不同而有差异。
- 支持常见 BC1/BC3/BC7 贴图；部分 mod 依赖游戏本体 ASTC 贴图时，本仓库只内置了雷狼龙 em057 的回退资源，其他本体贴图需要自行按相同方式补充。
- 骨骼功能是预览性质：读取 mod 附带 JSON 的骨骼平移并按权重修正预览，不修改导出 mesh 数据；不执行 REFramework Lua。
- 导出为 zip，需自行放回 mod 目录/启动器；不直接修改游戏存档或原始 pak。

## 免责声明

本项目是非官方粉丝工具，与 Capcom 无关联。游戏模型、贴图及相关资源版权归 Capcom 所有；本仓库不提供游戏本体。发布/分发自机关联资源前请遵守当地法律与平台规则，建议只发布代码并在 README 中说明用户需从自己的游戏提取资源。

## 第三方

见 `THIRD_PARTY_NOTICES.md` 与 `docs/` 下的许可证文件。使用第三方代码/数据前请自行确认其许可证。


## 许可证

本项目原创代码采用 **GPL-3.0** 许可证，完整条款见 `LICENSE`。

- 你可以使用、研究、修改和分发本项目，但分发修改版或衍生作品时必须同样使用 GPL-3.0 并公开对应源码。
- 不能把本项目改编成闭源专有软件后分发。
- `vendor/`、`static/vendor/`、`docs/Three.js-LICENSE.txt` 等第三方组件遵循各自许可证，不因本项目许可证而改变；分发前请核对并保留其许可声明。
- 游戏模型/贴图等资源版权归 Capcom 所有，不在本项目许可证授权范围内。
