# Wavetale 简体中文汉化 Mod v1.2

为 Steam 正版《Wavetale》（AppID 1823930）补上官方缺失的简体中文。

> 版本主题：Mod 管理器成为唯一日常工具 · 内置汉化 Mod · 居中磨砂面板 · 新增 Mod 开发指引

从 v1.2 起，日常使用只需要 **Wavetale Mod 管理器**。管理器自带「Wavetale 简体中文汉化」Mod，下载后打开、安装即可，不再需要单独运行安装器。汉化本身仍是纯资源型修改，不修改 `GameAssembly.dll`。

![Mod 管理器](https://raw.githubusercontent.com/xsxz01/Wavetale-CHS/v1.2/docs/assets/manager-main.png)

## 本版重点

### Mod 管理器成为唯一日常入口

`Wavetale_Mod_Manager.exe` 继续以单文件、窗口程序分发，并内置完整的汉化数据包：

- 首次打开自动查找 Steam 库中的 Wavetale，也可手动选择目录
- 在「管理 Mod」中直接安装内置汉化，无需额外下载 payload
- 导入外部 `.zip` Mod，逐文件 SHA256 校验
- 安装前自动备份，失败自动回滚
- 停用、恢复原版、备份快照管理、启动游戏都在同一个窗口完成

### 面板居中 + 高斯模糊磨砂效果

管理器界面重新调整为**居中面板**：背景保留紫粉色落日海面，面板背后的画面做**高斯模糊**，形成磨砂玻璃质感；标题、菜单项和状态信息在视觉上更集中，接近游戏主菜单的气质。

- 面板居中，宽屏与高 DPI 下保持稳定布局
- 背景高斯模糊，突出前景文字与操作
- 统一字体、渐变下划线与半透明面板
- 管理 Mod、备份与恢复、设置页沿用同一套视觉

### 安装器改为开发 / 备用工具

`Wavetale_CHS_Setup.exe` 的源码与构建脚本仍保留在仓库，但 v1.2 发布包不再把它作为日常安装入口：

- 日常用户只需要 Mod 管理器，管理器已内置汉化 Mod
- 安装器适合开发调试、离线分发或安装流程验证
- 与管理器共享同一套安装核心：SHA256 校验、备份、失败回滚

![安装器](https://raw.githubusercontent.com/xsxz01/Wavetale-CHS/v1.2/docs/assets/installer-main.png)

### 新增 Mod 开发指引

新增 [`docs/MOD_DEV_GUIDE.md`](MOD_DEV_GUIDE.md)，把 Mod 包格式与开发流程写成可操作的文档：

- 资源型 Mod 的基本形态与文件限制
- `manifest.json` 字段、示例与 zip 目录结构
- 用 `tools/build_mod.py`、`tools/finalize_manifest.py` 构建与刷新哈希
- PowerShell / Python 打包命令
- 导入、校验、安装、恢复的完整测试流程
- SHA256 不匹配、游戏更新覆盖、文件锁定、杀毒误报等常见问题
- 不要分发未授权游戏资源的安全提示

## 汉化内容（自 v1.0 起提供）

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

![语言页](https://raw.githubusercontent.com/xsxz01/Wavetale-CHS/v1.2/docs/assets/language-page.png)

![主菜单](https://raw.githubusercontent.com/xsxz01/Wavetale-CHS/v1.2/docs/assets/main-menu.png)

## 翻译编辑器

机翻为默认文本，可用仓库内的可视化编辑器继续人工微调。

![编辑器](https://raw.githubusercontent.com/xsxz01/Wavetale-CHS/v1.2/docs/assets/editor-main.png)

![编辑与搜索](https://raw.githubusercontent.com/xsxz01/Wavetale-CHS/v1.2/docs/assets/editor-edit.png)

## 安装

**Mod 管理器（推荐，唯一日常方式）**

1. 退出游戏；
2. 运行 `Wavetale_Mod_Manager.exe`；
3. 选择游戏目录，在「管理 Mod」中选中内置汉化并点击「安装」；
4. 进入游戏：`设置 → 语言 → 文本`，选择 **中文（简体）**。

需要还原时，在「管理 Mod」点击「停用」，或到「备份与恢复」恢复任一快照。

**安装器（开发 / 备用）**

1. 退出游戏；
2. 运行 `Wavetale_CHS_Setup.exe`，确认或选择游戏目录；
3. 点击“安装汉化”；
4. 进入游戏选择 **中文（简体）**。

管理器与安装器都会把被覆盖的文件备份到 `Wavetale_Data\.chs_backup\`，并写入 `.chs_install.json` 安装记录。

## 文件与校验

| 文件 | 大小 | SHA256 |
|---|---:|---|
| `Wavetale_Mod_Manager.exe` | 68,287,024 B (65.12 MB) | `C19651F0AC59FD8597CB6527A599A81BDC46F061DC1ECE6FD3775C2ADEA8769A` |
| `payload.zip`（独立汉化 Mod 包） | 35,590,844 B (33.94 MB) | `547CF48D7BFB4E6D5AC1033994CA6638ADAC700E3E503D88DBC645CFBC03A5DE` |
| `manifest.json` | 789 B | `1505AFA9DA7566533072A92B1DB4B0911144CDD286D05A0C45F24BE72B9E97BB` |
| `MOD_DEV_GUIDE.md` | 14,251 B | `27915FC89D4BE1294678D15552A5967991D889C31DB8BD42821E68C701C1D3A2` |
| `THIRD_PARTY_LICENSES.txt` | 4,301 B | `6A73F9541C2DE74158C0E7CF6B0A58EF774F5A780BF191F2D7EC9CC53EFE2BF2` |

> `Wavetale_Mod_Manager.exe` 已内嵌 `payload.zip`；独立 `payload.zip` 供导入/离线分发使用。

## 技术说明

- Unity 2019.4.40f1 / IL2CPP，纯资源型安装
- 文本位于 `resources.assets` 的 TextAsset（CSV + Yarn）
- 语言页是 `level3` 中静态摆放的菜单项，通过克隆现有项追加第 14 项
- 中文对话资源为 `*_zhTW`，并同步 `globalgamemanagers` 与 `sharedassets0.assets` 中的索引
- 中文字体以动态字体资产内嵌，不新增外部字体文件
- 管理器与安装器逐文件校验 SHA256，备份与回滚均有记录
- Mod 包格式、构建与测试流程见 [`docs/MOD_DEV_GUIDE.md`](MOD_DEV_GUIDE.md)

更详细的分析见仓库 `docs/TECH_NOTES.md` 与 `docs/LOCALIZATION_FLOW.md`。

## 已知限制

1. 文本以机器翻译为默认，专有名词和语气可能不完美；已对 63 条高频 UI 词条做人工校正，其余可用编辑器继续微调。
2. 游戏更新或 Steam“验证文件完整性”会覆盖 Mod，需要重新安装。
3. 管理器与安装器为 PyInstaller 单文件程序，部分杀毒软件可能误报，可加入白名单。
4. 仅支持 Windows 与 Steam 版游戏。
5. 同一时间只启用一个 Mod；不支持子目录路径或可执行文件。
6. 极少数生僻字或 emoji 可能缺字，属字体覆盖范围的正常限制。

## 字体许可

中文字体使用 **Noto Sans SC**，遵循 SIL Open Font License 1.1。

- 仓库：`tools/assets/fonts/LICENSE-OFL.txt`
- 发布包：`THIRD_PARTY_LICENSES.txt`

## 反馈

欢迎在 GitHub Issues 反馈翻译、排版或兼容性问题。提交时请附上：

- 游戏版本 / Steam AppID（1823930）
- 出问题的界面或对话截图
- `Wavetale_Data\Player.log`（如有）
