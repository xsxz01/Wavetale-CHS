# Wavetale Mod 开发指引

本指引面向想为 Steam 版《Wavetale》（AppID `1823930`）制作资源型 Mod 的开发者，说明 Mod 包格式、构建方式、安装行为与排错方法。文中的命令均在仓库根目录执行。

> 适用版本：Wavetale Mod 管理器 1.2.x 及以后。管理器源码与更简短的包格式说明见 [`mod_manager/README.md`](../mod_manager/README.md)。

## 1. Wavetale Mod 的基本形态

Wavetale 的 Mod 是**资源型 Mod**：用修改后的 Unity 资源文件替换 `Wavetale_Data` 目录下的同名文件，不注入 DLL、不修改 `GameAssembly.dll`，也不加载外部程序。

- Mod 文件安装到游戏根目录下的 `Wavetale_Data\`。
- Mod 管理器负责备份原文件、逐文件校验、失败回滚和卸载恢复。
- 管理器同一时间只启用一个 Mod，因为不同 Mod 通常会覆盖同一批 Unity 资源。
- 游戏更新或 Steam“验证文件完整性”会还原资源文件，需要重新安装 Mod。

一个典型的游戏目录：

```text
<SteamLibrary>\steamapps\common\Wavetale\
├─ Wavetale.exe
└─ Wavetale_Data\
   ├─ resources.assets
   ├─ globalgamemanagers
   ├─ level3
   └─ sharedassets0.assets
```

## 2. 前置条件

- Windows 10/11，Steam 正版《Wavetale》。
- 游戏至少启动过一次，确保 `Wavetale_Data` 已生成。
- 构建资源时需要 Python 3.10+；使用本仓库的打包脚本还需要 `UnityPy==1.25.3`：

  ```powershell
  pip install UnityPy==1.25.3
  ```

- 安装或测试前请先退出游戏，避免文件被占用。

## 3. Mod 包格式

Mod 包是一个 `.zip` 文件。zip 根目录必须有 `manifest.json`，其余资源文件与它平铺放在一起：

```text
my-mod.zip
├─ manifest.json
├─ resources.assets
├─ globalgamemanagers
├─ level3
└─ sharedassets0.assets
```

### 3.1 `manifest.json` 示例

```json
{
  "name": "示例 Wavetale Mod",
  "version": "1.0.0",
  "game_appid": "1823930",
  "built_at": "2026-12-09T12:00:00+08:00",
  "description": "可选的说明文字",
  "files": [
    {
      "path": "resources.assets",
      "size": 4262776,
      "sha256": "22f44cae20d5893116c46f22b041ac3a19dab187d6aad55559cf3c30c27ba6be"
    },
    {
      "path": "globalgamemanagers",
      "size": 324848,
      "sha256": "80aeb795180c4113d74c7afdaa02c34301a30f673ff47e7aaa7e7f3a019be296"
    }
  ]
}
```

> 示例中的 `size` 与 `sha256` 仅用于展示格式，请以实际文件为准；打包脚本会重新计算。

### 3.2 字段说明

| 字段 | 必填 | 说明 |
|---|---|---|
| `name` | 建议 | Mod 显示名；缺省时使用 zip 文件名 |
| `version` | 是 | 版本号，不能为空，会显示在管理器和安装记录中 |
| `game_appid` | 建议 | 填写 `"1823930"`；填写其他 AppID 会被拒绝导入 |
| `built_at` | 否 | ISO 8601 时间，仅用于展示 |
| `description` | 否 | 备注说明 |
| `files` | 是 | 非空数组，列出要安装的文件 |
| `files[].path` | 是 | `Wavetale_Data` 根目录下的单个文件名 |
| `files[].size` | 建议 | 文件字节数；提供时会与 zip 内实际大小比对 |
| `files[].sha256` | 是 | 文件内容的 SHA256，64 位十六进制字符串 |

### 3.3 文件限制

- `path` 只能是 `Wavetale_Data` 根目录下的**单个文件名**，不支持子目录、盘符、`..`、以点开头的文件名、Windows 保留名（`CON`、`NUL`、`COM1` 等）或非法字符。
- 目前安装器只识别以下 4 个资源文件，其他名字会在安装时被跳过：

  | 文件 | 作用 |
  |---|---|
  | `resources.assets` | 文本、CSV、Yarn 对话等 |
  | `globalgamemanagers` | `ResourceManager` 资源索引 |
  | `level3` | 语言菜单、部分 UI |
  | `sharedassets0.assets` | 平台语言、`DialogSettings`、字体等 |

- 不接受可执行文件（`.exe`、`.dll` 等），也不会安装 zip 中 `manifest.json` 之外的额外文件。
- 单个 zip 最多 128 个文件，`manifest.json` 最大 2 MB，解压后总大小上限 8 GB。
- 一次只启用一个 Mod；安装新 Mod 前需要先停用当前 Mod。

## 4. 用 `tools/build_mod.py` 构建资源 Mod

`tools/build_mod.py` 是本项目汉化 Mod 的参考实现：读取翻译数据，生成 `resources.assets`、`globalgamemanagers`、`level3`，并把平台语言与对话路径补丁合并进 `sharedassets0.assets`。

### 4.1 完整构建（含中文字体）

仓库根目录执行：

```powershell
python build_all.py
```

`build_all.py` 会依次执行字体补丁、资源打包、manifest 刷新；默认输出：

```text
dist/gamefiles/resources.assets
dist/gamefiles/globalgamemanagers
dist/gamefiles/level3
dist/gamefiles/sharedassets0.assets
dist/manifest.json
```

### 4.2 只运行资源打包

```powershell
python tools/build_mod.py `
  --game "D:\Program Files (x86)\Steam\steamapps\common\Wavetale" `
  --data "D:\Workspace\Wavetale_chs\data" `
  --out  "D:\Workspace\Wavetale_chs\dist\gamefiles" `
  --manifest "D:\Workspace\Wavetale_chs\dist\manifest.json" `
  --version "1.0.0"
```

常用参数：

| 参数 | 说明 |
|---|---|
| `--game` | 游戏根目录（含 `Wavetale_Data`） |
| `--data` | 翻译数据目录，默认仓库 `data/` |
| `--out` | 输出目录，默认 `dist/gamefiles/` |
| `--manifest` | manifest 路径，默认输出目录的上一级 `manifest.json` |
| `--version` | 写入 manifest 的版本号 |
| `--fixture` | 用内置占位数据自测，不读取 `data/zhHans` |
| `--no-platform` | 跳过 `sharedassets0.assets` 平台语言补丁 |

构建会先在临时目录完成并重新加载校验，全部通过后才原子写入 `--out`；失败不会留下半成品。

> 若只替换文本、不做字体或平台语言修改，可以先用 `--no-platform` 生成 3 个资源文件，再自行补充 manifest。需要中文字体或中文语言菜单时，使用 `build_all.py` 或确保 `sharedassets0.assets` 已由字体步骤生成。

### 4.3 刷新 manifest

如果在构建后又修改了资源文件（例如追加字体或手动替换），需要重新计算大小和 SHA256：

```powershell
python tools/finalize_manifest.py `
  --dir "D:\Workspace\Wavetale_chs\dist\gamefiles" `
  --manifest "D:\Workspace\Wavetale_chs\dist\manifest.json" `
  --version "1.0.0"
```

### 4.4 打成 zip

最省事的方式是复用仓库的打包脚本，它会逐个校验 manifest 中的 SHA256：

```powershell
python installer/make_payload.py `
  --gamefiles "D:\Workspace\Wavetale_chs\dist\gamefiles" `
  --manifest  "D:\Workspace\Wavetale_chs\dist\manifest.json" `
  --out       "D:\Workspace\Wavetale_chs\dist\my-mod.zip"
```

也可以用一个不依赖第三方库的 Python 片段自己打包（会重新计算哈希）：

```python
import hashlib
import json
import zipfile
from pathlib import Path

src = Path("dist/gamefiles")
out = Path("dist/my-mod.zip")
names = ["resources.assets", "globalgamemanagers", "level3", "sharedassets0.assets"]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


files = []
for name in names:
    path = src / name
    if path.is_file():
        files.append({
            "path": name,
            "size": path.stat().st_size,
            "sha256": sha256(path),
        })

manifest = {
    "name": "我的 Wavetale Mod",
    "version": "1.0.0",
    "game_appid": "1823930",
    "built_at": "2026-12-09T12:00:00+08:00",
    "description": "示例 Mod",
    "files": files,
}

with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
    archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    for item in files:
        archive.write(src / item["path"], item["path"])

print(out, len(files), "files")
```

PowerShell 查看单个文件哈希：

```powershell
Get-FileHash .\dist\gamefiles\resources.assets -Algorithm SHA256
```

如果坚持用 `Compress-Archive`，请先把 `manifest.json` 与资源文件复制到同一个临时目录，再对该目录内容打包，确保 zip 根目录就是 `manifest.json`：

```powershell
$stage = "dist\pack"
New-Item -ItemType Directory -Force $stage | Out-Null
Copy-Item dist\gamefiles\* $stage -Force
Copy-Item dist\manifest.json $stage -Force
Compress-Archive -Path "$stage\*" -DestinationPath dist\my-mod.zip -Force
```

## 5. 导入、测试与恢复

1. 运行 `Wavetale_Mod_Manager.exe`，在“设置与关于”里确认或选择游戏目录。
2. 进入“管理 Mod”，点击“导入 Mod 包”，选择刚生成的 `.zip`。
3. 选中该 Mod，先点“校验”确认包内文件 SHA256 正常，再点“安装”。
4. 进入游戏：`设置 → 语言 → 文本 → 中文（简体）`（汉化 Mod），或按 Mod 自身说明验证。
5. 需要还原时，在“管理 Mod”点“停用”，或到“备份与恢复”恢复任一快照。

管理器相关路径：

| 内容 | 位置 |
|---|---|
| 配置 | `%LOCALAPPDATA%\WavetaleModManager\config.json` |
| 日志 | `%LOCALAPPDATA%\WavetaleModManager\logs\manager.log` |
| 导入的 Mod 包 | `%LOCALAPPDATA%\WavetaleModManager\mods\*.zip` |
| 便携 Mod（可选） | exe 同级的 `mods\*.zip` |
| 安装记录 | `Wavetale_Data\.chs_install.json` |
| 备份 | `Wavetale_Data\.chs_backup\<时间戳>\` |

推荐开发循环：修改资源 → 重新构建 → 打包 → 导入 → 校验 → 安装 → 启动验证 → 停用。每次重新打包时提升 `version`，便于在管理器和安装记录中区分。

## 6. 安装、卸载与备份行为

管理器复用安装器的安装核心，流程如下：

1. 校验游戏目录，读取并解析 zip 中的 `manifest.json`。
2. 解包到临时目录，逐文件校验 SHA256；大小与 manifest 不符会中止。
3. 把将被覆盖的原文件备份到 `Wavetale_Data\.chs_backup\<YYYYMMDD-HHMMSS>\`，并写入 `backup_manifest.json`。
4. 先把新文件复制为临时文件，复制后再次校验 SHA256，再原子替换目标文件。
5. 原子写入 `Wavetale_Data\.chs_install.json` 安装记录。
6. 任一步失败：用备份还原已替换文件、删除本次新建的文件与安装记录，然后把错误交给界面。

备份目录结构：

```text
Wavetale_Data\
├─ .chs_backup\
│  └─ 20261209-120000\
│     ├─ backup_manifest.json
│     ├─ resources.assets
│     ├─ globalgamemanagers
│     ├─ level3
│     └─ sharedassets0.assets
└─ .chs_install.json
```

- `backup_manifest.json` 记录创建时间、游戏目录、备份类型，以及每个文件是否原本存在、备份前的 SHA256。
- `.chs_install.json` 记录 Mod 名称、版本、安装时间、备份目录，以及每个文件的 `sha256_before` / `sha256_after`。
- 卸载按安装记录恢复原文件，并删除 Mod 新建的文件；是否保留备份由管理器设置决定。
- 从“备份与恢复”恢复旧快照前，管理器会先创建一份 `*-safety` 安全备份；恢复会清除当前安装记录，如仍需 Mod 请重新安装。

## 7. 常见问题

### SHA256 不匹配

- 确认打包后没有再移动、重命名或用文本编辑器修改资源文件。
- 重新运行 `finalize_manifest.py` 或打包脚本，让 manifest 与 zip 内实际文件一致。
- zip 传输损坏时重新下载或重新打包；不要手工改 manifest 里的哈希。
- 注意二进制文件必须按二进制方式复制，不能经过会改变换行符的工具。

### `size` 与 manifest 不符

`size` 是字节数。若手动填写，请使用 `path.stat().st_size` 或 `Get-Item <文件> | Select-Object Length` 获取；不确定时可以省略 `size`，管理器只校验 SHA256。

### 游戏更新后 Mod 失效

Steam 更新或“验证游戏文件完整性”会把 `Wavetale_Data` 恢复为原版。重新在管理器中安装即可；旧备份仍可用于对比或恢复，但不要把它当作永久存档。

### 文件被占用 / 安装失败

游戏、Steam 或杀毒软件可能锁住资源文件。先完全退出游戏，必要时关闭占用文件的程序后重试。管理器会自动回滚，不会留下半安装状态。

### 杀毒软件误报

`Wavetale_Mod_Manager.exe` 与安装器是 PyInstaller 单文件程序，可能被误报。请从官方 Release 下载并核对 SHA256，再把文件加入杀毒软件白名单；不要为了安装 Mod 关闭实时防护或下载来源不明的“补丁”。

### 导入时提示 AppID 不符

`game_appid` 必须是 `"1823930"`。如果写成了其他游戏或数字类型以外的奇怪值，管理器会拒绝导入。

### 提示“已有启用的 Mod”

同一时间只能启用一个 Mod。先停用当前 Mod（管理器会恢复原版），再安装新的；不要在游戏运行中强行覆盖文件。

### 语言菜单没有中文

确认安装的是本项目汉化 Mod，并且安装后重启游戏；检查 `设置 → 语言 → 文本` 是否出现第 14 项“中文（简体）”。若游戏刚更新过，请重新安装。

### 备份不能删除

当前启用 Mod 正在使用的备份会被保护。先停用 Mod，或在“备份与恢复”中确认该快照不再被引用后再删除。

## 8. 安全与分发

- **不要分发未授权的游戏资源。** 只打包你拥有权利或已获得授权的内容；整份游戏资源、破解文件、绕过校验的程序都不应放进 Mod。
- 不要打包或要求用户运行 `.exe`、`.dll`、脚本等可执行内容；资源型 Mod 只需要资源文件和 `manifest.json`。
- 分发前核对 SHA256，附上版本号与适用游戏版本；提醒用户从官方渠道下载管理器。
- 遵守游戏 EULA、Steam 订阅协议以及所使用字体/素材的许可证（本项目字体为 Noto Sans SC，SIL OFL 1.1）。

## 9. 相关文档

- [`mod_manager/README.md`](../mod_manager/README.md)：管理器页面、构建与测试
- [`docs/DATA_SCHEMA.md`](DATA_SCHEMA.md)：manifest 与翻译数据结构
- [`docs/TECH_NOTES.md`](TECH_NOTES.md)：资源修改与语言菜单实现细节
- [`docs/LOCALIZATION_FLOW.md`](LOCALIZATION_FLOW.md)：提取、翻译、打包全流程
