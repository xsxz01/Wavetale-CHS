# Wavetale 简体中文汉化 Mod

《Wavetale》Steam 版（AppID 1823930）官方提供多种语言文本，但没有简体中文。本项目在不修改 `GameAssembly.dll` 的前提下，以纯资源替换的方式补齐 UI、成就、全部对话和中文动态字体，并在游戏语言菜单中**新增第 14 个语言项**——原有语言保持不变。

项目同时提供一套完整的工具链：游戏风格的单文件安装器、可管理安装/备份/恢复/启动的 Mod 管理器，以及方便人工微调机翻的可视化翻译编辑器。

## 交付物

### 1. 单文件安装器

`Wavetale_CHS_Setup.exe`，双击即可运行，无终端窗口。

- 游戏风格向导界面，自动检测 Steam 库中的 Wavetale，也可手动选择目录
- 安装前逐文件校验 SHA256，并自动备份将被覆盖的资源文件
- 失败自动回滚；支持一键“卸载 / 恢复原版”

![安装器](docs/assets/installer-main.png)

### 2. Mod 管理器

`Wavetale_Mod_Manager.exe`，用于日常管理汉化 Mod。

- 查看安装状态、安装/卸载汉化
- 管理备份与恢复，避免游戏更新后无法回退
- 直接启动游戏
- 识别带 `manifest.json` 的外部 zip Mod

![Mod 管理器](docs/assets/manager-main.png)

### 3. 可视化翻译编辑器

只依赖 Python 标准库（Tkinter），无需安装第三方包。

- 默认显示机器翻译，人工译文为空时回退到机翻（带 `〔机〕` 标记）
- 按 KEY / 原文 / 译文搜索，按类型、文件、状态过滤
- 人工译文直接写回 `data/translations.json`，可导出 `data/zhHans/**`
- 已对 63 条高频 UI 词条做过人工校正，其余条目可继续微调

![翻译编辑器](docs/assets/editor-main.png)

![编辑与搜索](docs/assets/editor-edit.png)

### 4. 游戏内中文界面

主菜单、设置页、语言页均使用中文显示；对话字幕为中文，语音可保持英语。

![主菜单](docs/assets/main-menu.png)

![语言页](docs/assets/language-page.png)

## 安装与使用

发布包可从 [Releases](https://github.com/xsxz01/Wavetale-CHS/releases) 下载。也可以按下方步骤使用本地构建产物。

**方式一：安装器（推荐）**

1. 退出游戏；
2. 运行 `Wavetale_CHS_Setup.exe`，确认游戏目录；
3. 点击“安装汉化”，等待校验与复制完成；
4. 进入游戏：`设置 → 语言 → 文本`，选择 **中文（简体）**。

**方式二：Mod 管理器**

1. 打开 `Wavetale_Mod_Manager.exe`，选择游戏目录；
2. 点击“安装”；
3. 需要还原时点击“卸载 / 恢复原版”。

安装器与管理器都会把被覆盖的文件备份到 `Wavetale_Data\.chs_backup\`，并写入安装记录 `.chs_install.json`。新存档默认文本语言即为简体中文，已有存档可在设置中手动切换。

## 功能与数据量

| 内容 | 条目数 |
|---|---:|
| UI / 系统文本 | 885 |
| 成就 | 94 |
| 对话（10 个场景的 Yarn 脚本） | 1,938 |
| **合计** | **2,917** |

- 语言菜单新增第 14 项“中文（简体）”，原有语言不受影响
- 新增 Noto Sans SC 动态字体，中文文本覆盖率 100%，GB2312 一级字覆盖率 100%
- 对话资源、`ResourceManager` 索引与 `DialogSettings.scriptPaths` 同步更新，中文对白可正常加载
- 支持“中文字幕 + 英语语音”

## 技术方案简述

- Unity 2019.4.40f1 / IL2CPP，纯资源型修改，不触碰游戏可执行代码
- 文本位于 `resources.assets` 的 TextAsset（CSV + Yarn），新增中文列与中文对话资源
- 语言页是 `level3` 中静态摆放的菜单项，通过克隆现有项追加第 14 项
- 游戏对话系统只接受 4 字符语言代码，因此内部槽位沿用 `zhTW`，界面显示“中文（简体）”
- 中文字体以动态 `TMP_FontAsset` 内嵌，并挂入全部原字体的 fallback 链
- 安装器/管理器对每个资源文件做 SHA256 校验，备份、安装、回滚均有记录

更详细的分析见 [`docs/TECH_NOTES.md`](docs/TECH_NOTES.md) 与 [`docs/LOCALIZATION_FLOW.md`](docs/LOCALIZATION_FLOW.md)。

## 构建

环境要求：Windows、Python 3.10+、已安装 Steam 版 Wavetale。

```powershell
pip install UnityPy==1.25.3 pyinstaller
python build_all.py
```

`build_all.py` 会依次完成字体补丁 → 资源打包 → manifest 校验 → 安装器与管理器构建。常用参数：

```powershell
python build_all.py --skip-installer   # 跳过安装器构建
python build_all.py --skip-manager     # 跳过管理器构建
python build_all.py --translate        # 重新提取并机器翻译（耗时较长）
```

翻译数据已随仓库提供，日常构建不需要重新机翻。

## 目录结构

```
data/source/            从游戏提取的原始 CSV / Yarn
data/zhHans/            机翻 + 人工微调后的导出数据
data/translations.json  编辑器主数据（2,917 条）
tools/                  提取、翻译、资源打包、字体补丁、校验
editor/                 可视化翻译编辑器
installer/              单文件安装器
mod_manager/            Mod 管理器
dist/                   构建产物（安装器、管理器、payload、游戏资源）
docs/                   技术文档、发布说明与截图
```

## 已知限制

1. **机翻为默认文本**：专有名词和语气可能不够理想，可用编辑器人工微调；目前已人工校正 63 条高频 UI 词条。
2. **游戏更新会覆盖**：Steam 更新或“验证文件完整性”会还原资源文件，需要重新安装；管理器保留的备份可用于恢复。
3. **杀毒软件误报**：安装器与管理器为 PyInstaller 单文件程序，部分杀毒软件可能误报，可加入白名单。
4. **仅支持 Windows 与 Steam 版**：依赖 Steam 库检测与 Windows 文件路径。
5. 极少数生僻字或 emoji 可能缺字，属字体覆盖范围的正常限制。

## 字体许可

中文字体使用 **Noto Sans SC**，遵循 SIL Open Font License 1.1。

- 字体文件：`tools/assets/fonts/NotoSansSC-Regular.otf`
- 许可证：`tools/assets/fonts/LICENSE-OFL.txt`
- 发布包内同时提供 `THIRD_PARTY_LICENSES.txt`

## 反馈

欢迎在 [GitHub Issues](https://github.com/xsxz01/Wavetale-CHS/issues) 反馈翻译、排版或兼容性问题。提交时请附上：

- 游戏版本 / Steam AppID（1823930）
- 出问题的界面或对话截图
- `Wavetale_Data\Player.log`（如有）
