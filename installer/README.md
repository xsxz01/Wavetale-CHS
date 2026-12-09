# Wavetale 简体中文汉化 · 单文件安装器

一个 **单文件、窗口、无终端** 的安装器：`Wavetale_CHS_Setup.exe`。
界面参考游戏主菜单，改为 **游戏菜单风格的多页向导**：紫粉天空 + 落日背景、
**居中磨砂玻璃面板**（高斯模糊背景 + 深色半透明 + 圆角）、居中大标题与细横线、
大字号菜单项；一页只做一件事，不再把功能平铺在一屏。

- 技术栈：Python 3.14 + Tkinter（标准库）+ Pillow（背景 / 磨砂面板位图）+ PyInstaller 6.22.3
- 打包方式：`--onefile --windowed`，payload 以 `--add-data` 内嵌，运行时从 `sys._MEIPASS/payload/payload.zip` 读取
- 入口：`installer/installer.py`；视觉主题：`installer/theme.py`；核心逻辑：`installer/install_core.py`（无 Tkinter 依赖，可独立测试）

## 界面截图

| 页面 | 截图 |
|---|---|
| 欢迎 / 选择游戏（主界面） | `docs/assets/installer-welcome.png` |
| 主界面副本 | `docs/assets/installer-main.png` |
| 确认安装 | `docs/assets/installer-confirm.png` |
| 安装进度 | `docs/assets/installer-progress.png` |
| 安装完成 | `docs/assets/installer-done.png` |
| 维护 / 恢复原版 | `docs/assets/installer-maintain.png` |

截图来自构建后的 `Wavetale_CHS_Setup.exe`（欢迎 / 确认 / 进度 / 完成，PrintWindow 抓取）；
维护页为源码模式同分辨率截图（ImageGrab）。进度页为安装过程中的中间状态。
截图使用 manifest `v1.2.0` 的演示 payload（当前汉化内容版本），安装器自身版本同为 `v1.2.0`。

## 页面结构（向导）

1. **欢迎 / 选择游戏**
   - 大标题「Wavetale / 简体中文汉化」，标题下细横线
   - 游戏目录显示 + 自动检测 + 浏览；路径有效后才允许继续
   - 状态行（原版 / 已安装 vX / 目录无效），安装包版本与文件数
   - 菜单项：开始安装（已安装时显示「重新安装」）、维护 / 恢复原版、退出
2. **确认安装**
   - 只显示：游戏目录、汉化版本、将安装的文件列表与数量、备份位置说明
   - 已安装时提示「会先恢复原版再安装新版本」
   - 「开始安装」「返回」
3. **安装进度**
   - 独立页面，只有百分比、进度条、当前步骤与 4 行日志摘要
   - 不混入路径选择、卸载等其它功能；安装中禁止关闭窗口
4. **完成**
   - 「安装完成」、版本、安装目录
   - 醒目提示：进入游戏 `设置 → 语言 → 文本 → 简体中文`
   - 备份位置、还原入口提示
   - 「启动游戏」「打开游戏目录」「关闭」
5. **维护 / 恢复原版**（从欢迎页单独进入，不与安装页混在一起）
   - 显示当前状态、安装时间、备份目录（相对游戏目录）
   - 「恢复后保留备份目录」开关
   - 「恢复原版」「返回」；恢复失败时可选择强制恢复
   - 恢复完成后进入「已恢复原版」结果页

## 视觉与实现

- 窗口 1100×700（按系统 DPI 与屏幕尺寸缩放到 0.82–1.55 倍，支持高 DPI；固定尺寸、居中）
- 背景：Pillow 在 2 倍超采样下绘制渐变天空、花瓣状云影、落日与水面反光/波纹，再缩放到窗口尺寸
  （Pillow 缺失时自动退回 Canvas 矢量绘制，功能不受影响）
- 面板：**水平 / 垂直居中**的磨砂玻璃矩形（占窗口约 66.5% × 84%，1100×700 下约 731×588），
  左右两侧均露出天空与落日
- 磨砂效果：取背景中面板矩形 → `GaussianBlur`（约 22px，随面板宽度自适应 18–30px）→
  叠加深紫黑半透明（约 57%–64%，上浅下深）→ 4 倍超采样圆角遮罩 → 1px 高光描边 + 轻微投影；
  生成的整窗背景图与面板覆盖图作为 Canvas 位图，面板区域仍能透出背景的紫粉色块与光晕
- 页面内容直接绘制在 Canvas 上（文字 / 分隔线 / 进度条 / 卡片），因此不会用不透明 Frame 盖住模糊背景；
  仅输入框、按钮、日志框等小控件使用实色，并与面板深色融合
- 字体：优先 `Microsoft YaHei UI` / `Microsoft YaHei`；大标题使用 `Georgia` 衬线字体
- 颜色：紫 / 粉天空、暖白落日、深紫灰面板、浅粉强调色（见 `installer/theme.py` 的调色板）
- 控件：大字号文字菜单项（悬停短横线高亮）、自绘细长进度条、方块开关，避免系统控件破坏风格
- 所有文件操作都在 `install_core.py`；UI 只负责导航、线程与队列更新，不复制核心逻辑
- 只用标准库 + Pillow；截图脚本属于开发期工具，不是安装器运行依赖

## 文件结构

```
installer/
  installer.py         # GUI 入口 + 多页向导（也支持 --selftest 无窗口自检）
  theme.py             # 调色板、字体、背景/磨砂面板位图、Canvas 菜单按钮等
  install_core.py      # 检测 / payload / 安装 / 回滚 / 卸载（公开行为保持不变）
  selftest.py          # 端到端自检（假游戏），被测试脚本和 exe 复用
  make_payload.py      # 把 dist/gamefiles + manifest 打成 payload.zip（或测试 payload）
  make_icon.py         # 纯标准库生成 icon.ico
  version_info.txt     # exe 版本信息资源（1.2.0.0）
  icon.ico             # 构建时生成（可删除，会自动重建）
  README.md
build_installer.ps1    # 一键构建脚本
.build/installer_test/ # 测试产物（假游戏、测试 payload、测试版 exe、测试结果）
```

## 构建

```powershell
# 真实发布构建（需要 dist/gamefiles + dist/manifest.json 已就绪）
pwsh -File build_installer.ps1 -RequireReal

# 强制重建 payload（gamefiles / manifest 更新后）
pwsh -File build_installer.ps1 -RequireReal -Rebuild

# 开发自测：使用小型测试 payload，构建测试版 exe，不覆盖 dist 发布产物
pwsh -File build_installer.ps1 -TestPayload
```

构建脚本流程：

1. 检查 `dist/gamefiles/*` 与 `dist/manifest.json`；若 payload 不存在或比输入旧，调用 `installer/make_payload.py` 生成 `dist/payload.zip`（逐个校验 manifest 中的 SHA256，不一致直接失败）。
2. 若真实数据不存在（且未加 `-RequireReal`），改用测试 payload，产物写到 `.build/installer_test/Wavetale_CHS_Setup_test.exe`，**不会**生成 `dist/Wavetale_CHS_Setup.exe`。
3. 生成图标（`installer/icon.ico`）。
4. PyInstaller 构建：`--onefile --windowed --add-data "dist/payload.zip;payload"`（Pillow 会被自动打包，用于背景与磨砂面板）。
5. 运行核心逻辑测试（`.build/installer_test/run_tests.py`），再运行 exe 的 `--selftest` 验证内嵌 payload。
6. 输出 exe 大小、SHA256、payload 版本。

其他开关：`-SkipTests`、`-SkipExeSelftest`、`-NoIcon`、`-Output <路径>`。

产物：

| 文件 | 说明 |
|---|---|
| `dist/Wavetale_CHS_Setup.exe` | 发布版（真实 payload） |
| `dist/payload.zip` | 内嵌用 payload（可复用） |
| `.build/installer_test/Wavetale_CHS_Setup_test.exe` | 测试 payload 版本 |

## 安装器功能

### 1. 自动检测

- 注册表 `HKCU\Software\Valve\Steam\SteamPath`（含 HKLM 兜底）
- 解析 `<Steam>/steamapps/libraryfolders.vdf`（新旧两种格式）以及各库中的同名文件，递归收集所有库
- 在每个库的 `steamapps/common/Wavetale` 中要求存在 `Wavetale.exe` 与 `Wavetale_Data/`
- 也可「浏览 ...」手动选择；选择后会校验目录
- 开发 / 便携场景可用环境变量 `WAVETALE_CHS_GAME_DIR` 指定初始目录（无效则忽略）

### 2. 安装

1. 校验目标目录、manifest 版本、`game_appid`（必须为 1823930）
2. 解包内嵌 payload 到临时目录，逐文件校验 SHA256（失败则不动游戏）
3. 只备份**将被覆盖**的原始文件到：
   `Wavetale_Data\.chs_backup\<YYYYmmdd-HHMMSS>\`
   备份目录内附 `backup_manifest.json`（原始 SHA256 清单）
4. 复制 `resources.assets` / `globalgamemanagers` / `level3` / `sharedassets0.assets`
   （以 manifest 为准，存在哪个装哪个）
5. 每个文件复制后立即校验 SHA256，全部通过后原子写入
   `Wavetale_Data\.chs_install.json`
6. 任一步失败：自动用备份还原已替换的文件、删除新建文件与安装记录
7. 成功后进入完成页，提示：**请在游戏内 设置 → 语言 → 文本 中选择「简体中文」**

安装记录示例：

```json
{
  "schema": 1,
  "name": "Wavetale 简体中文汉化",
  "version": "1.1.0",
  "payload_built_at": "2026-12-09T09:00:00+08:00",
  "installed_at": "2026-12-09T09:05:00+08:00",
  "game_dir": "D:\\...\\Wavetale",
  "backup_dir": "D:\\...\\Wavetale_Data\\.chs_backup\\20261209-090500",
  "files": [
    {
      "path": "resources.assets",
      "existed": true,
      "backup_name": "resources.assets",
      "sha256_before": "…",
      "sha256_after": "…"
    }
  ]
}
```

`existed=false` 表示该文件原版不存在，卸载时会直接删除。

### 3. 卸载 / 恢复原版（维护页）

- 从欢迎页进入「维护 / 恢复原版」，与安装向导完全分开
- 读取 `.chs_install.json`，按记录逐个恢复备份（恢复前校验备份 SHA256）
- 原版不存在的文件直接删除
- 删除安装记录；备份目录默认删除，可勾选「恢复后保留备份目录」
- 备份缺失或损坏时提示，可选择「强制恢复」（忽略校验）
- 已安装状态下再次安装会先恢复原版再安装（确认页会明确提示）

### 4. 自检（无窗口）

```powershell
Wavetale_CHS_Setup.exe --selftest result.json
```

在临时目录构造假游戏，完整执行安装 / 校验 / 卸载 / 回滚 / 损坏 payload / 目录检测，
结果写入 JSON（`ok` 为总开关）。构建脚本会用它验证 exe 内嵌的 payload。

## 测试

```powershell
# 只跑核心逻辑测试（默认测试 payload）
python .build\installer_test\run_tests.py --rebuild

# 用真实 payload 跑（含“真实原始文件副本”集成测试）
python .build\installer_test\run_tests.py --payload dist\payload.zip

# 指定真实游戏目录 / 输出结果 JSON
python .build\installer_test\run_tests.py --real-game "D:\...\Wavetale" --json-out out.json
```

覆盖内容（41 项检查）：

- payload 加载、manifest 版本 / AppID、SHA256
- 假游戏安装：备份内容、安装记录、重复安装拒绝
- 卸载：原文件恢复、新建文件删除、记录删除、备份删除 / 保留
- 复制阶段失败、写记录阶段失败 → 回滚
- 损坏 payload → 拒绝安装且不改动游戏
- 目录校验、Steam 自动检测
- 真实游戏原始文件副本的安装 / 恢复（不修改真实游戏）
- 边界：未安装时卸载、非 zip payload、manifest 缺 version

`.build/installer_test/fake_game/` 是持久的假游戏目录，可直接用于 GUI 手动测试：
选择该目录 → 安装 → 检查 `Wavetale_Data\.chs_backup\` 与 `.chs_install.json` → 卸载。
测试会把它重置为干净状态。

## 开发 / 截图辅助

以下开关只用于开发与文档截图，不影响普通用户：

| 方式 | 作用 |
|---|---|
| `WAVETALE_CHS_PAYLOAD` | 指定 payload.zip 或 payload 目录（优先于内嵌数据） |
| `WAVETALE_CHS_GAME_DIR` | 指定初始游戏目录（便携 / 测试用） |
| `Wavetale_CHS_Setup.exe --demo` | 需同时设置 `WAVETALE_CHS_GAME_DIR`；自动从欢迎页走到确认页并开始安装，便于截图 / 冒烟测试 |
| `.build/installer_ui/capture.py` | 源码模式逐页截图（Pillow）；`CAPTURE_SCALE=0.82` 可模拟低分辨率，`CAPTURE_OUT=<目录>` 可改输出目录 |
| `.build/installer_ui/capture_exe.py` | 运行构建后的 exe，用 PrintWindow 截图 |

## 开发约定

- 安装器只处理 manifest 中的这 4 个文件：`resources.assets`、`globalgamemanagers`、`level3`、`sharedassets0.assets`；其他条目会提示忽略。
- 安装器不修改 `dist/gamefiles` 与其他子任务目录。
- `payload.zip` 结构为根目录扁平：`manifest.json` + 上述文件。
- 界面只调用 `install_core.py` 的公开函数；不复制安装 / 回滚逻辑。
- 修改 `install_core.py` 后建议跑一次 `run_tests.py`，再重新构建 exe。

## 风险与注意事项

- **Steam“验证游戏文件完整性”会覆盖汉化文件**：需要重新安装；此时 `.chs_install.json` 指向的备份仍可恢复原版，但建议先卸载再验证。
- **杀毒/管家误报**：PyInstaller 单文件程序常见误报，可签名或添加排除项；不解压到游戏目录（只解压到临时目录）。
- **游戏运行中安装**：文件被占用会复制失败并自动回滚；建议先退出游戏。
- **备份占用空间**：只备份被覆盖的文件（当前约 11 MB；加入 `sharedassets0.assets` 后约 70 MB），默认卸载后删除。
- **重复安装**：安装记录存在时不会直接覆盖；确认页会说明先恢复再装，避免备份链混乱。
- **payload 与游戏版本不匹配**：manifest 只校验自身哈希与 AppID，无法判断游戏版本；若游戏更新后资源结构变化，需重新构建 payload。安装记录会记录版本，建议发布时提升 `manifest.version`。
- **仅支持 Windows**：依赖注册表与 Tkinter；源码模式运行需要 Python 3.14 + Tk。
- **界面语言**：中文（简体），依赖系统“Microsoft YaHei UI”字体（Windows 10/11 默认自带）。

## 版本

- 安装器 1.2.0：面板改为**水平 / 垂直居中**的磨砂玻璃面板（背景高斯模糊 + 深色半透明 +
  圆角 + 高光描边 + 投影），页面文字直接绘制在 Canvas 上，左右均露出背景；版本号 1.2.0
- 安装器 1.1.0：改为游戏主菜单风格的多页向导（欢迎 / 确认 / 进度 / 完成 + 独立维护页）
- 截图：`docs/assets/installer-welcome.png`、`installer-main.png`、`installer-confirm.png`、
  `installer-progress.png`、`installer-done.png`、`installer-maintain.png`
