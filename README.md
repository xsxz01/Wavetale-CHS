# Wavetale 简体中文汉化 Mod

Steam 正版《Wavetale》（AppID 1823930）的简体中文语言包 Mod。游戏本身支持 18 种文本语言，但没有简体中文；本 Mod 通过修改 Unity 资源加入中文文本、对话、字体和语言菜单项，无需修改 `GameAssembly.dll`。

## 直接使用

**安装器（推荐）**

```
D:\Workspace\Wavetale_chs\dist\Wavetale_CHS_Setup.exe
```

- 单文件、窗口程序、无终端
- 自动检测 Steam 库中的 Wavetale，也支持手动选择目录
- 安装前自动备份原文件到 `Wavetale_Data\.chs_backup\`
- 支持“卸载/恢复原版”
- 安装后进入游戏：`设置 → 语言 → 文本`，选择 **中文（简体）**
- 新增第 14 个语言菜单项，原有 13 种语言（含丹麦语 Dansk）保持不动

> 说明：游戏语言菜单原本是 13 个写死的 `MenuSelection`。本 Mod 克隆了其中一项的 GameObject/组件层级，追加为第 14 项，并写入 `MenuPage.menuItems`；丹麦语项保留。内部语言代码使用 `zhTW`（游戏对话系统只识别 4 字符代码），界面显示“中文（简体）”。新存档默认文本语言已经是中文。

**翻译编辑器**

```
python D:\Workspace\Wavetale_chs\editor\translator_editor.py
```

- 默认显示机器翻译，人工译文为空时显示机翻（带 `〔机〕` 标记）
- 支持按 KEY / 原文 / 译文搜索，按类型/文件/状态过滤
- 人工微调后保存到 `data/translations.json`，再导出 `data/zhHans/*.csv|yarn`
- 机翻数据已包含：UI 885 条、成就 94 条、对话 1938 条

## 目录

```
data/source/          从游戏提取的原始 CSV / Yarn
data/zhHans/          机器翻译 + 人工微调后的导出数据
data/translations.json  编辑器主数据（2917 条）
tools/extract.py      提取原始文本
tools/translate.py    机器翻译（Google，带缓存/断点续跑）
tools/build_mod.py    Unity 资源打包
tools/font_patch.py   中文动态字体补丁
tools/finalize_manifest.py  刷新 manifest 哈希
tools/smoke_test.py   游戏内冒烟测试（自动备份/恢复）
editor/               可视化翻译编辑器
installer/            安装器源码
dist/gamefiles/       打包后的游戏资源（4 个文件）
dist/Wavetale_CHS_Setup.exe  最终安装器
```

## 构建

完整重建（字体 → 资源 → manifest → 安装器）：

```powershell
cd D:\Workspace\Wavetale_chs
python build_all.py
```

只重建资源与安装器（翻译数据已存在）：

```powershell
python tools/font_patch.py --game "D:\Program Files (x86)\Steam\steamapps\common\Wavetale" --out dist\gamefiles
python tools/build_mod.py --game "D:\Program Files (x86)\Steam\steamapps\common\Wavetale" --out dist\gamefiles
python -c "import sys; sys.path.insert(0,'tools'); import font_patch; font_patch.patch_tmp_settings(r'dist\gamefiles\resources.assets')"
python tools/finalize_manifest.py
pwsh -File build_installer.ps1 -RequireReal -Rebuild
```

## 已实现/已验证

- 主菜单、设置页等 UI 已显示中文，字体渲染正常（Noto Sans SC 动态字体）
- `Localization` / `Achievements` CSV 增加 `zhTW` 列与 `LANG_ZH` 行
- 10 个场景 Yarn 对话文件改为 `*_zhTW`，同步修改 `ResourceManager` 和 `DialogSettings.scriptPaths`
- 语言页新增第 14 个菜单项“中文（简体）”，原有 13 种语言（含 Dansk）保持不变
- 平台语言配置追加中文槽位 16
- `TMP_Settings` 全局 fallback 加入中文字体；22 个原字体保持不改
- 安装器 41 项核心逻辑测试 + 27 项 exe 自检通过
- 资源打包后重新加载校验通过（CSV/Yarn/ResourceManager/LanguagePage/DialogSettings）

## 已知限制/注意

1. 游戏语言页新增第 14 个菜单项，原有 13 种语言（含丹麦语）不受影响；内部仍用 4 字符槽 `zhTW` 以兼容对话系统。
2. 机翻是默认文本，专有名词/语气可能不理想，请用编辑器人工微调；已对 63 条高频 UI 词条做过人工校正（如 Exit→退出、Mouse→鼠标）。
3. 游戏更新或 Steam“验证文件完整性”会覆盖 Mod，需要重新安装。
4. 安装器是 PyInstaller 单文件程序，部分杀毒软件可能误报；可加入白名单。
5. 字体使用 Noto Sans SC（SIL OFL 1.1），许可证见 `tools/assets/fonts/LICENSE-OFL.txt` 与 `dist/THIRD_PARTY_LICENSES.txt`。

## 产物校验

```
dist/Wavetale_CHS_Setup.exe
SHA256 AEFEEAC9EE2375B67617E730E62D7B1C32A0B64824A5DDA570648343D8D103E9
size   48,189,057 bytes (45.96 MB)
```

`dist/manifest.json` 包含 4 个资源文件的 SHA256；安装器会逐文件校验。
