# Wavetale 简体中文汉化 · 单文件安装器

一个 **单文件、窗口、无终端** 的安装器：`Wavetale_CHS_Setup.exe`。
用户双击后选择游戏目录，点“安装汉化”即可；随时可以一键恢复原版。

- 技术栈：Python 3.14 + Tkinter（标准库）+ PyInstaller 6.22.3
- 打包方式：`--onefile --windowed`，payload 以 `--add-data` 内嵌，运行时从 `sys._MEIPASS/payload/payload.zip` 读取
- 入口：`installer/installer.py`；核心逻辑：`installer/install_core.py`（无 Tkinter 依赖，可独立测试）

## 文件结构

```
installer/
  installer.py         # GUI 入口（也支持 --selftest 无窗口自检）
  install_core.py      # 检测 / payload / 安装 / 回滚 / 卸载
  selftest.py          # 端到端自检（假游戏），被测试脚本和 exe 复用
  make_payload.py      # 把 dist/gamefiles + manifest 打成 payload.zip（或测试 payload）
  make_icon.py         # 纯标准库生成 icon.ico
  version_info.txt     # exe 版本信息资源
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
pwsh -File build_installer.ps1 -Rebuild

# 开发自测：使用小型测试 payload，构建测试版 exe，不覆盖 dist 发布产物
pwsh -File build_installer.ps1 -TestPayload
```

构建脚本流程：

1. 检查 `dist/gamefiles/*` 与 `dist/manifest.json`；若 payload 不存在或比输入旧，调用 `installer/make_payload.py` 生成 `dist/payload.zip`（会逐个校验 manifest 中的 SHA256，不一致直接失败）。
2. 若真实数据不存在（且未加 `-RequireReal`），改用测试 payload，产物写到 `.build/installer_test/Wavetale_CHS_Setup_test.exe`，**不会**生成 `dist/Wavetale_CHS_Setup.exe`。
3. 生成图标（`installer/icon.ico`）。
4. PyInstaller 构建：`--onefile --windowed --add-data "dist/payload.zip;payload"`。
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
- 也可“浏览 ...”手动选择；选择后会校验目录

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
7. 成功后提示：**请在游戏内 设置 → 语言 中选择「简体中文」**

安装记录示例：

```json
{
  "schema": 1,
  "name": "Wavetale 简体中文汉化",
  "version": "1.0.0",
  "payload_built_at": "2026-12-08T23:30:42+08:00",
  "installed_at": "2026-12-08T23:40:00+08:00",
  "game_dir": "D:\\...\\Wavetale",
  "backup_dir": "D:\\...\\Wavetale_Data\\.chs_backup\\20261208-234000",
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

### 3. 卸载 / 恢复原版

- 读取 `.chs_install.json`，按记录逐个恢复备份（恢复前校验备份 SHA256）
- 原版不存在的文件直接删除
- 删除安装记录；备份目录默认删除，界面勾选“卸载时保留备份目录”可保留
- 备份缺失或损坏时提示，可选择“强制恢复”（忽略校验）
- 已安装状态下再次点“安装汉化”会询问是否先恢复再重装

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

## 开发约定

- 安装器只处理 manifest 中的这 4 个文件：`resources.assets`、`globalgamemanagers`、`level3`、`sharedassets0.assets`；其他条目会提示忽略。
- 安装器不修改 `dist/gamefiles` 与其他子任务目录。
- `payload.zip` 结构为根目录扁平：`manifest.json` + 上述文件。
- 修改 `install_core.py` 后建议跑一次 `run_tests.py`，再重新构建 exe。

## 风险与注意事项

- **Steam“验证游戏文件完整性”会覆盖汉化文件**：需要重新安装；此时 `.chs_install.json` 指向的备份仍可恢复原版，但建议先卸载再验证。
- **杀毒/管家误报**：PyInstaller 单文件程序常见误报，可签名或添加排除项；不解压到游戏目录（只解压到临时目录）。
- **游戏运行中安装**：文件被占用会复制失败并自动回滚；建议先退出游戏。
- **备份占用空间**：只备份被覆盖的文件（当前约 11 MB；加入 `sharedassets0.assets` 后约 70 MB），默认卸载后删除。
- **重复安装**：安装记录存在时拒绝直接覆盖，界面会先恢复再装，避免备份链混乱。
- **payload 与游戏版本不匹配**：manifest 只校验自身哈希与 AppID，无法判断游戏版本；若游戏更新后资源结构变化，需重新构建 payload。安装记录会记录版本，建议发布时提升 `manifest.version`。
- **仅支持 Windows**：依赖注册表与 Tkinter；源码模式运行需要 Python 3.14 + Tk。
- **界面语言**：中文（简体），依赖系统“Microsoft YaHei UI”字体（Windows 10/11 默认自带）。
