# Android 构建说明

## 直接打包

`android/assets/pyroot.zip` 已包含便携 Python 3.14 运行时、`modstudio/server.py`、`static/`、`assets/`、`vendor/`。直接运行：

```bash
python3 tools/pack.py ../dist/MHRise-Mod-Studio-unsigned.apk
```

`pack.py` 需要：
- Java 21（`java`、`javac` 在 PATH，或设置 `JAVA` / `JAVAC`）
- `tools/r8.jar` 随仓库提供

输出未签名 APK，请用你自己的 keystore 签名。

## 重新生成 pyroot.zip（通常不需要）

`tools/build_pyroot.py` 需要：

- 一个 Termux Python 3.14 前缀目录（包含 `bin/python3.14`）
- `APPSTAGE`：包含 `server.py`、`static/`、`assets/`、`vendor/` 的暂存目录

例如：

```bash
export TERMUX_PREFIX=/path/to/termux-prefix
export APPSTAGE=/path/to/staged/modstudio
python3 tools/build_pyroot.py
```

## 签名

```bash
keytool -genkeypair -keystore my-release.jks -alias mykey -keyalg RSA -keysize 2048 -validity 10000
zipalign -p -f 4 MHRise-Mod-Studio-unsigned.apk MHRise-Mod-Studio-aligned.apk
apksigner sign --ks my-release.jks --ks-key-alias mykey \
  --out MHRise-Mod-Studio.apk MHRise-Mod-Studio-aligned.apk
```

签名文件和密码不要提交到 Git。
