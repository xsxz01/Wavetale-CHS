# Wavetale 简体中文汉化 Mod v1.1

为 Steam 正版《Wavetale》（AppID 1823930）补上官方缺失的简体中文。

> 版本主题：新增 Mod 管理器 · 安装器改为游戏风格向导 · 文档与截图完善

本版在 v1.0 汉化内容的基础上，新增 **Mod 管理器**，并把安装器改造成 **游戏风格向导**，同时补齐文档与界面截图。汉化本身仍是纯资源型修改，不修改 `GameAssembly.dll`。

> 后续版本提示：v1.2 起 Mod 管理器已内置汉化 Mod，成为唯一日常工具；安装器改为开发 / 备用方式。

![主菜单](https://raw.githubusercontent.com/xsxz01/Wavetale-CHS/v1.1/docs/assets/main-menu.png)

## 本版新增

### Mod 管理器

`Wavetale_Mod_Manager.exe`，单文件、窗口程序，用于日常管理汉化。

- 显示当前安装状态，一键安装 / 卸载汉化
- 备份与恢复：游戏更新或验证完整性后可快速还原
- 直接从管理器启动游戏
- 支持识别带 `manifest.json` 的外部 zip Mod
- 安装前逐文件校验 SHA256，失败自动回滚

![Mod 管理器](https://raw.githubusercontent.com/xsxz01/Wavetale-CHS/v1.1/docs/assets/manager-main.png)

### 安装器游戏风格向导

- 界面改为与游戏风格一致的向导式布局
- 自动检测 Steam 库，仍支持手动选择目录
- 安装前备份将被覆盖的资源文件，安装后逐文件校验
- 卸载 / 恢复原版保持可用

![安装器](https://raw.githubusercontent.com/xsxz01/Wavetale-CHS/v1.1/docs/assets/installer-main.png)

### 文档与截图

- README 重写：交付物介绍、安装步骤、数据量、构建方式与已知限制
- 新增可视化编辑器截图
- 发布说明补充 v1.1 资源清单、文件大小与 SHA256 校验

## 汉化内容（v1.0 起提供）

- **真正新增语言项**：在语言菜单中追加第 14 项“中文（简体）”，原有语言保持不变
- **完整文本翻译**：2,917 条
  - UI / 系统文本：885 条
  - 成就：94 条
  - 对话：1,938 条（10 个场景的 Yarn 脚本）
- **中文动态字体**：新增 Noto Sans SC 动态 `TMP_FontAsset`，挂入全部原字体的 fallback 链
  - 中文文本覆盖率 100%，GB2312 一级字覆盖率 100%
- **对话完整可用**：同步更新 `ResourceManager` 与 `DialogSettings.scriptPaths`，中文对白正常加载
- **默认语言**：新存档默认文本语言为简体中文，已有存档可在设置中切换
- 内部语言槽位沿用 4 字符代码 `zhTW` 以兼容对话系统，界面显示“中文（简体）”

![语言页](https://raw.githubusercontent.com/xsxz01/Wavetale-CHS/v1.1/docs/assets/language-page.png)

## 翻译编辑器

机翻为默认文本，可用仓库内的可视化编辑器继续人工微调。

![编辑器](https://raw.githubusercontent.com/xsxz01/Wavetale-CHS/v1.1/docs/assets/editor-main.png)

![编辑与搜索](https://raw.githubusercontent.com/xsxz01/Wavetale-CHS/v1.1/docs/assets/editor-edit.png)

## 安装

**安装器**

1. 退出游戏；
2. 运行 `Wavetale_CHS_Setup.exe`，确认或选择游戏目录；
3. 点击“安装汉化”；
4. 进入游戏：`设置 → 语言 → 文本`，选择 **中文（简体）**。

**Mod 管理器**

1. 运行 `Wavetale_Mod_Manager.exe`；
2. 选择游戏目录并点击“安装”；
3. 需要还原时点击“卸载 / 恢复原版”。

安装器与管理器都会把被覆盖的文件备份到 `Wavetale_Data\.chs_backup\`，并写入 `.chs_install.json` 安装记录。

## 文件与校验

| 文件 | 大小 | SHA256 |
|---|---:|---|
| `Wavetale_CHS_Setup.exe` | 48,191,381 B (45.96 MB) | `71246732A3FE741CC96CB01E924D8D576D73490BC1B37768BE9CB2AF6FA8CDD4` |
| `Wavetale_Mod_Manager.exe` | 68,283,440 B (65.12 MB) | `B597829EAD57A8F13FA397A8644088D5BD3D06A394466CC0E874FF436A7F9FF8` |
| `payload.zip` | 35,590,844 B (33.94 MB) | `2EAA9F1307D218572791B484C1B90FC4D6E463AEC6D342A1A4F3EF49FA501925` |
| `manifest.json` | 789 B | `2C3308F819750ED3D2A0997FFCCE4226731E282733B966E644B2B40FE79533D2` |
| `THIRD_PARTY_LICENSES.txt` | 4,301 B | `6A73F9541C2DE74158C0E7CF6B0A58EF774F5A780BF191F2D7EC9CC53EFE2BF2` |

安装器内嵌的 4 个资源文件：`resources.assets`、`globalgamemanagers`、`level3`、`sharedassets0.assets`。

## 技术说明

- Unity 2019.4.40f1 / IL2CPP，纯资源型安装
- 文本位于 `resources.assets` 的 TextAsset（CSV + Yarn）
- 语言页是 `level3` 中静态摆放的菜单项，通过克隆现有项追加第 14 项
- 中文对话资源为 `*_zhTW`，并同步 `globalgamemanagers` 与 `sharedassets0.assets` 中的索引
- 中文字体以动态字体资产内嵌，不新增外部字体文件
- 安装器与管理器逐文件校验 SHA256，备份与回滚均有记录

更详细的分析见仓库 `docs/TECH_NOTES.md` 与 `docs/LOCALIZATION_FLOW.md`。

## 已知限制

1. 文本以机器翻译为默认，专有名词和语气可能不完美；已对 63 条高频 UI 词条做人工校正，其余可用编辑器继续微调。
2. 游戏更新或 Steam“验证文件完整性”会覆盖 Mod，需要重新安装。
3. 安装器与管理器为 PyInstaller 单文件程序，部分杀毒软件可能误报，可加入白名单。
4. 仅支持 Windows 与 Steam 版游戏。

## 字体许可

中文字体使用 **Noto Sans SC**，遵循 SIL Open Font License 1.1。

- 仓库：`tools/assets/fonts/LICENSE-OFL.txt`
- 发布包：`THIRD_PARTY_LICENSES.txt`

## 反馈

欢迎在 GitHub Issues 反馈翻译、排版或兼容性问题。提交时请附上：

- 游戏版本 / Steam AppID（1823930）
- 出问题的界面或对话截图
- `Wavetale_Data\Player.log`（如有）
