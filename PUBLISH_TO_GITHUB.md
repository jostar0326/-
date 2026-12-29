# 发布到 GitHub

## 0. 填写仓库描述

仓库 About 描述、Topics 和 Release 说明已写在 `GITHUB_DESCRIPTION.md`，直接复制即可。

GitHub CLI 也可以直接设置：

```bash
gh repo edit --description "怪物猎人崛起/曙光外观 MOD 的模型、MDF 材质与贴图预览编辑器（Android 离线 App + 本地网页版）" \
  --add-topic monster-hunter-rise --add-topic mhrise --add-topic modding --add-topic threejs --add-topic android --add-topic python
```

## 1. 创建仓库

在 GitHub 新建一个空仓库（例如 `MHRise-Mod-Studio`），不要勾选初始化 README。

## 2. 初始化并推送

在本目录执行（把 `<你的用户名>` 和 `<仓库名>` 换成实际值）：

```bash
git init
git branch -M main
git add .
git commit -m "Initial commit: MHRise Mod Studio v3.5.1"
git remote add origin https://github.com/<你的用户名>/<仓库名>.git
git push -u origin main
```

如果使用 SSH，把远程地址换成 `git@github.com:<你的用户名>/<仓库名>.git`。

## 3. 上传 APK 作为 Release

```bash
git tag v3.5.1
git push origin v3.5.1
```

在 GitHub 仓库的 **Releases → Draft a new release** 中：
- Tag 选 `v3.5.1`
- 标题：`MHRise 模型工坊 v3.5.1`
- 上传 `release/MHRise模型工坊-v3.5.1.apk`
- 说明可以复制 README 的功能简介和安装说明

## 4. 仓库设置建议

- Description：`Monster Hunter Rise / Sunbreak mod model and material preview editor (Android + local web)`
- Topics：`monster-hunter-rise`, `modding`, `threejs`, `android`, `mhrise`
- 不需要提交任何 `.jks` / keystore / 密码；`.gitignore` 已忽略。
- GitHub Actions 已配置：推送后会在 `dist/` 生成网页版 zip 和未签名 APK 工件（不会签名，也不会自动发布 Release）。

## 5. 发布前确认

- 本仓库包含 `vendor/`、`android/assets/pyroot.zip` 和 `static/vanilla_tex/`（游戏提取贴图回退），请确认第三方许可证/资源分发规则。
- 仓库不包含原开发者的签名 keystore；请使用自己的 keystore 给 APK 签名。
- README 中已包含非官方粉丝项目免责声明。
