# 数据与接口契约

> **最终实现说明**：翻译源文件仍使用 `zhHans` 列/文件名（便于人工维护），
> `tools/build_mod.py` 在打包时自动把 CSV 列改为 `zhTW`，把
> `<SCENE>_zhHans.yarn` 写成 `<SCENE>_zhTW` TextAsset，并同步
> `ResourceManager` 与 `DialogSettings.scriptPaths`。游戏内部槽位是
> `zhTW`（enum 16），不是 `zhHans`。见 `docs/TECH_NOTES.md` 顶部修正。

所有子任务必须遵守本文件的路径和 JSON 结构，避免互相覆盖。

## 目录所有权

| 目录/文件 | 负责人 |
|---|---|
| `tools/extract.py`, `tools/translate.py`, `data/source/**`, `data/zhHans/**`, `data/translations.json` | 数据/翻译子任务 |
| `tools/unity_common.py`, `tools/build_mod.py`, `dist/gamefiles/resources.assets`, `dist/gamefiles/globalgamemanagers`, `dist/gamefiles/level3` | 资产打包子任务 |
| `tools/font_patch.py`, `dist/gamefiles/sharedassets0.assets`, `docs/FONT_NOTES.md` | 字体子任务 |
| `editor/**` | 编辑器子任务 |
| `installer/**`, `build_installer.ps1` | 安装器子任务 |
| `docs/LOCALIZATION_FLOW.md` | 流程验证子任务 |
| `README.md`, `build_all.py` | 主 agent 最后整合 |

不要修改别人的文件。需要共享的代码放到 `tools/unity_common.py`（由资产打包子任务先创建，其他子任务只读使用；如未就绪可自行复制最小实现）。

## 翻译主数据：`data/translations.json`

UTF-8，结构：

```json
{
  "version": 1,
  "generated_at": "2026-12-08T12:00:00+08:00",
  "entries": [
    {
      "id": "ui:AREA_CANDLE",
      "kind": "ui",
      "file": "Localization",
      "key": "AREA_CANDLE",
      "source": "Candle Hill",
      "machine": "烛丘",
      "manual": "",
      "status": "machine",
      "note": ""
    },
    {
      "id": "achv:ACHI_ABOUTTIME",
      "kind": "achievement",
      "file": "Achievements",
      "key": "ACHI_ABOUTTIME",
      "source": "Its A-Boat Time",
      "machine": "该乘船了",
      "manual": "",
      "status": "machine",
      "note": ""
    },
    {
      "id": "dlg:DANDELION:DANDELION_BainePun_010_EN:0",
      "kind": "dialog",
      "file": "DANDELION",
      "key": "DANDELION_BainePun_010_EN",
      "line": 0,
      "source": "Not too bad, eh?",
      "machine": "还不错，是吧？",
      "manual": "",
      "status": "machine",
      "note": ""
    }
  ]
}
```

- `kind`: `ui` | `achievement` | `dialog`
- `status`: `machine`（机翻）| `edited`（人工修改过）| `reviewed`（已校对）| `todo`（无翻译/保留原文）
- 编辑器优先使用 `manual`，为空则用 `machine`，再为空则用 `source`。
- `id` 必须稳定、唯一。行号变化时 dialog 的 `line` 仅作辅助，导出以 `key` 匹配。

## 原始数据

- `data/source/localization.csv`：游戏原始 `Localization` TextAsset，UTF-8，保留原表头/列顺序
- `data/source/achievements.csv`：原始 `Achievements`
- `data/source/dialog/<SCENE>_enUS.yarn`：英文 Yarn 原文（每个场景一个）
- 可选：`data/source/dialog/<SCENE>_<code>.yarn` 其他语言原文

## 导出数据（供打包器使用）

- `data/zhHans/localization.csv`
  - 列与原始相同，但新增 `zhHans` 列（建议放在 `KEY` 之后或最后一列；打包器按表头查找，不依赖位置）
  - 所有 `SOURCE` 原始列保持不变
- `data/zhHans/achievements.csv`
- `data/zhHans/dialog/<SCENE>_zhHans.yarn`
  - 与英文 Yarn 行数、KEY、`\x00\x00` 前缀、`@` 分隔符、换行完整对应
  - 只替换 `@` 之后的文本

## 打包器输入/输出

`tools/build_mod.py`：

```
python tools/build_mod.py \
  --game "D:\Program Files (x86)\Steam\steamapps\common\Wavetale" \
  --data "D:\Workspace\Wavetale_chs\data" \
  --out "D:\Workspace\Wavetale_chs\dist\gamefiles"
```

输出（覆盖）：
- `dist/gamefiles/resources.assets`
- `dist/gamefiles/globalgamemanagers`
- `dist/gamefiles/level3`
- `dist/gamefiles/sharedassets0.assets`（如果字体补丁存在；由字体子任务生成，打包器不要覆盖）
- `dist/manifest.json`：

```json
{
  "name": "Wavetale 简体中文汉化",
  "version": "1.0.0",
  "built_at": "2026-12-08T12:00:00+08:00",
  "game_appid": "1823930",
  "files": [
    {"path": "resources.assets", "sha256": "..."},
    {"path": "globalgamemanagers", "sha256": "..."},
    {"path": "level3", "sha256": "..."}
  ]
}
```

## 安装器

- 输入：`dist/gamefiles/**` + `dist/manifest.json`
- 单文件窗口程序（PyInstaller `--onefile --windowed`），入口 `installer/installer.py`
- 功能：
  1. 自动检测 Steam 库中的 Wavetale（注册表 `HKCU\Software\Valve\Steam\SteamPath` + `steamapps/libraryfolders.vdf`，也允许手动选择）
  2. 校验目标目录含 `Wavetale.exe` 和 `Wavetale_Data`
  3. 备份原始文件到 `Wavetale_Data\.chs_backup\`（只备份一次，记录 manifest）
  4. 复制 `dist/gamefiles` 中的文件到 `Wavetale_Data`
  5. 写入 `Wavetale_Data\.chs_install.json`（版本、时间、文件列表）
  6. 提供“卸载/恢复原版”按钮
  7. 全部操作有日志和进度条；失败可回滚
- 构建脚本：`build_installer.ps1`，输出 `dist/Wavetale_CHS_Setup.exe`

## 编辑器

- 入口：`editor/translator_editor.py`
- 只依赖 Python 标准库（Tkinter/ttk），可直接 `python editor/translator_editor.py`
- 读取 `data/translations.json`
- 功能：
  - 三栏/表格：KEY、原文、机翻、人工译文、状态
  - 搜索（key/原文/译文）、按 kind/file/status 过滤
  - 双击/选中后在下方编辑人工译文
  - 标记 `edited`/`reviewed`/`todo`
  - 保存回 `data/translations.json`（原子写入、UTF-8）
  - 导入/导出 `data/zhHans/*.csv` / `*.yarn`（可选）
  - 统计：总数、已翻译、人工修改、待处理
- 默认显示机翻；人工译文为空时显示机翻并在表格中用灰色提示。

## 机器翻译

- 使用 Google 免费端点（构建时）：
  `https://translate.googleapis.com/translate_a/single?client=gtx&sl=en&tl=zh-CN&dt=t&q=...`
- 需要代理时读取环境变量 `HTTP_PROXY/HTTPS_PROXY`（本机可用 `http://127.0.0.1:10801`）
- 必须缓存：`data/.cache/translate.json`，key 为 `sha256(源文本)`，避免重复请求
- 批量/限速/重试；失败保留 `machine=""` 并标记 `todo`
- 保护占位符 `{0}`、`{1}`、`<...>`、`[[...]]`、`\n`、`\r\n`、`\x00`
