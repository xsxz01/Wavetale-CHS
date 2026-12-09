# Wavetale Mod 管理器

一个**单文件、窗口、无终端**的 Mod 管理器：`Wavetale_Mod_Manager.exe`。

界面沿用《Wavetale》主菜单的气质：居中的磨砂玻璃面板，两侧透出紫粉色落日海面；面板内的标题、下划线、大字号菜单项与大量留白都随面板一起居中。管理器负责：

- 自动检测 Steam 库中的 Wavetale，也可以手动选择游戏目录
- 管理内置的「Wavetale 简体中文汉化」Mod（从内嵌 payload 安装，管理器自带，无需安装器）
- 导入第三方 `.zip` Mod 包，逐文件 SHA256 校验后安装
- 安装前自动备份原文件，失败自动回滚；随时停用并恢复原版
- 浏览 / 恢复 / 删除 `.chs_backup` 备份快照
- 启动游戏、打开游戏目录、附加启动参数、查看日志
- 设置页与「Mod 包格式」区域提供「Mod 开发指南」链接（浏览器打开仓库文档）

> 版本：管理器 **1.2.0**。内置汉化数据包的版本由 `dist/payload.zip` 里的
> `manifest.json` 决定；构建脚本只校验管理器版本，不限制 payload 版本，
> 界面徽标与安装记录会显示 payload 自身的版本。
> 若主任务后续替换 payload，重建管理器即可自动跟随，不需要改代码。

![主页](../docs/assets/manager-main.png)

![管理 Mod](../docs/assets/manager-mods.png)

![备份与恢复](../docs/assets/manager-backups.png)

> 截图由 exe 自身离屏渲染生成：`Wavetale_Mod_Manager.exe --screenshot docs\assets`。
> 另外还会生成 `manager-settings.png`。

## 页面

| 页面 | 内容 |
|---|---|
| 主页 | 游戏目录与状态（原版 / 已安装版本）、管理 Mod、备份与恢复、启动游戏、打开游戏目录、设置与退出 |
| 管理 Mod | 内置 / 已导入 / 外部 `mods\*.zip` 列表；状态、版本、文件数、体积；安装 / 停用 / 校验；导入 Mod 包；打开 Mod 目录；分页；「Mod 包格式」区域内的「查看开发指南」链接 |
| 备份与恢复 | `.chs_backup\*` 快照列表；恢复 / 删除；当前使用中的备份会保护；打开备份目录 |
| 设置与关于 | 游戏路径、Mod 目录、启动参数、停用后是否保留备份、管理器与数据包版本、日志、「Mod 开发指南」、保存并返回 |

所有安装 / 卸载 / 校验 / 恢复都在后台线程执行，界面显示进度条、百分比和最近日志，
不会卡住窗口；操作期间禁止关闭窗口，避免把游戏文件留在中间状态。

## 文件结构

```
mod_manager/
  main.py          # 入口：GUI / --selftest / --screenshot / --version
  mm_ui.py         # Tkinter 窗口、命中区域、确认框、输入框、后台任务
  mm_render.py     # 纯 PIL 渲染：背景、面板、四个页面、弹窗、可点击区域
  mm_core.py       # 配置、Mod 目录扫描、zip 适配、安装/卸载/校验/备份/恢复/启动
  mm_selftest.py   # 无窗口自检（假游戏）
  README.md
build_mod_manager.ps1              # 一键构建
.build/mod_manager_test/           # 自动化测试、构建产物、日志、截图
dist/Wavetale_Mod_Manager.exe      # 构建产物
```

## 构建

前置条件：

- Python 3.14（`python` 在 PATH 中）
- PyInstaller 6.22.3
- Pillow（`python -m pip install pillow`）
- `dist/payload.zip` 已由主任务生成

```powershell
cd D:\Workspace\Wavetale_chs
pwsh -File build_mod_manager.ps1
```

脚本流程：

1. 检查 Python / PyInstaller / Pillow / `dist/payload.zip`，读取 payload 版本；
2. 校验 `mod_manager/mm_core.py` 中 `APP_VERSION == "1.2.0"`（payload 版本不限制）；
3. 生成 exe 版本资源（1.2.0.0）并调用 PyInstaller：
   `--onefile --windowed --add-data "dist\payload.zip;payload" --paths installer`；
4. 运行 `.build\mod_manager_test\run_tests.py`（58 项，假游戏）；
5. 运行 exe `--selftest`（37 项，验证内嵌 payload、四个页面渲染与开发指南入口）；
6. 运行 exe `--screenshot docs\assets` 生成文档图；
7. 输出大小、SHA256、payload 版本，并写 `.build\mod_manager_test\build\build_summary.json`。

常用开关：

```powershell
pwsh -File build_mod_manager.ps1 -SkipScreenshots
pwsh -File build_mod_manager.ps1 -SkipTests -SkipExeSelftest
pwsh -File build_mod_manager.ps1 -GameDir "D:\SteamLibrary\steamapps\common\Wavetale"
pwsh -File build_mod_manager.ps1 -Output "D:\release\Wavetale_Mod_Manager.exe"
```

## 使用

1. 双击 `Wavetale_Mod_Manager.exe`；首次启动会自动查找 Wavetale，找不到时在
   「设置与关于」里点「浏览…」选择包含 `Wavetale.exe` 的目录。
2. 进入「管理 Mod」，选中内置汉化，点「安装」。
3. 进入游戏：**设置 → 语言 → 文本 → 中文（简体）**。
4. 需要还原时，在同一个列表点「停用」，或在「备份与恢复」里恢复到任一快照。

路径：

| 内容 | 位置 |
|---|---|
| 配置 | `%LOCALAPPDATA%\WavetaleModManager\config.json` |
| 日志 | `%LOCALAPPDATA%\WavetaleModManager\logs\manager.log` |
| 导入的 Mod 包 | `%LOCALAPPDATA%\WavetaleModManager\mods\*.zip` |
| 便携 Mod（可选） | exe 同级的 `mods\*.zip`，存在时自动扫描 |
| 安装记录 | `Wavetale_Data\.chs_install.json` |
| 备份 | `Wavetale_Data\.chs_backup\<时间戳>\` |

## Mod 包格式

zip 内需要包含 `manifest.json`（放在根目录或与文件相同的子目录）：

```json
{
  "name": "示例 Mod",
  "version": "1.0.0",
  "game_appid": "1823930",
  "built_at": "2026-12-09T08:00:00+08:00",
  "description": "可选说明",
  "files": [
    {
      "path": "resources.assets",
      "sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
      "size": 123456
    }
  ]
}
```

约束：

- `path` 只能是 `Wavetale_Data` 根目录下的**单个文件名**；不支持子目录、盘符、
  `..`、Windows 保留名或非法字符。
- `sha256` 必须是 64 位十六进制；`size` 为字节数（提供时会和 zip 内实际大小比对）。
- `game_appid` 可选；提供时必须是 `1823930`，否则拒绝导入。
- zip 内除 `manifest.json` 外的多余文件不会安装。
- 同一时间只启用一个 Mod（Wavetale Mod 都会覆盖同一批 Unity 资源）；安装新 Mod
  前请先停用当前 Mod，管理器会提示并自动恢复原版。

完整的打包 / 开发说明见仓库文档
[`docs/MOD_DEV_GUIDE.md`](../docs/MOD_DEV_GUIDE.md)；管理器「设置与关于」页和
「管理 Mod → Mod 包格式」区域都提供「Mod 开发指南」链接，点击后由系统浏览器打开
<https://github.com/xsxz01/Wavetale-CHS/blob/main/docs/MOD_DEV_GUIDE.md>。

管理器自带「Wavetale 简体中文汉化」Mod：payload 由构建时内嵌（`--add-data`），
无需单独运行安装器；在「管理 Mod」页选中内置条目点「安装」即可。

安装流程（复用 `installer/install_core.py`）：

1. 解包到临时目录，逐文件校验 SHA256；
2. 备份将被覆盖的原文件到 `.chs_backup\<时间戳>\`，写入 `backup_manifest.json`；
3. 复制到 `Wavetale_Data`，每个文件复制后再次校验；
4. 原子写入 `.chs_install.json`；
5. 任一步失败：用备份还原已替换文件、删除新建文件与记录，再把异常交给界面。

## 自检 / 测试

```powershell
# exe 自检：假游戏安装、校验、卸载、备份恢复、导入、损坏包、页面渲染
dist\Wavetale_Mod_Manager.exe --selftest selftest.json

# 源码级完整测试（58 项）
python .build\mod_manager_test\run_tests.py --payload dist\payload.zip

# 只看真实游戏状态（只读，不改文件）
python .build\mod_manager_test\run_tests.py --real-game "D:\...\Wavetale"
```

覆盖内容：

- 内置 payload 加载、SHA256、安装记录、重复安装拒绝
- 假游戏安装 / 校验 / 卸载 / 原文件恢复 / 备份保留
- 备份恢复、恢复前安全备份、缺失备份预检失败且不改游戏
- 外部 zip 导入、重名复用 / 加后缀、安装、校验、卸载
- 损坏 SHA256、子目录路径、路径穿越、错误 AppID、错误 size、损坏 manifest
- 备份删除保护、损坏备份标记与删除
- 四个页面 1000×680 离屏渲染、GUI 页面切换与输入弹窗
- 设置页 / 「Mod 包格式」区域的 Mod 开发指南入口与地址
- 真实游戏只读识别（不写入）

## 实现说明

- 安装 / 卸载 / 备份 / 回滚完全复用 `installer/install_core.py`，未修改 installer 目录。
- 外部 zip 由 `mm_core.ZipModPackage` 适配成 `install_core.install()` 需要的最小 payload
  接口，因此同样具备逐文件校验、备份和失败回滚。
- 界面用 Pillow 离屏绘制成图片，Tkinter 只负责显示和命中区域；因此没有 ttk 控件的
  白色边框，能做到居中磨砂玻璃面板（背景高斯模糊 + 深色半透明 + 圆角遮罩）、
  渐变下划线和统一字体。字体使用系统自带的微软雅黑 / Segoe UI，不内嵌游戏美术或
  字体文件。
- exe 内嵌 `payload.zip`（`--add-data`），运行时从 `sys._MEIPASS\payload\payload.zip`
  读取；`--selftest` 会在临时目录验证它。
- 高 DPI：启动时声明 DPI 感知，按屏幕 DPI 渲染 1.0–1.6 倍尺寸；截图模式固定 1000×680。

## 已知限制 / 风险

1. 同一时间只能启用一个 Mod；Mod 文件只支持 `Wavetale_Data` 根目录下的文件。
2. 游戏运行中安装会因文件占用失败；管理器会回滚，建议先退出游戏。
3. Steam「验证游戏文件完整性」或游戏更新会覆盖 Mod，需要重新安装。
4. 备份会占用磁盘空间（当前汉化约 70 MB/份）；可在「备份与恢复」页删除旧备份。
5. PyInstaller 单文件程序可能被杀毒软件误报；本工具不解压到游戏目录。
6. 恢复旧备份会清除当前安装记录；如仍需 Mod，请重新安装。
7. 无代码签名；发布时请自行校验 SHA256。

## 版本说明

- 管理器版本：1.2.0（`mm_core.APP_VERSION`）
- 内置数据包版本：读取内嵌 `payload.zip` 的 manifest（当前 payload 为 1.1.0；
  主任务换成 1.2.0 payload 后重建管理器即可，无需改代码）。
- 界面：1000×680 画布上的磨砂玻璃面板（`PANEL_X0=198`、`PANEL_X1=802`，
  水平居中；背景区域先 `GaussianBlur(26)`，再叠加约 64% 深紫黑与圆角遮罩）。
- 构建脚本会提示 `dist\manifest.json` 与 `payload.zip` 版本不一致，但不会修改它们；
  若主任务重建 payload，请重新运行 `build_mod_manager.ps1`。
