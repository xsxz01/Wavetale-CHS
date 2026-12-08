# Wavetale 简体中文翻译词条编辑器

Windows 桌面可视化编辑器，用于审阅/微调 `data/translations.json` 中的机翻文本，并导出供打包器使用的 `data/zhHans/**`。

只依赖 **Python 3.10+ 标准库**（Tkinter/ttk），不需要安装任何第三方包。

## 运行

```powershell
cd D:\Workspace\Wavetale_chs
python editor\translator_editor.py
```

指定其他数据目录（便于测试或处理副本）：

```powershell
python editor\translator_editor.py --data-dir D:\some\path\data
```

无界面自检（不打开窗口，验证加载/搜索/保存/导出/导入）：

```powershell
python editor\translator_editor.py --self-test
```

## 数据加载规则

1. 默认读取项目下 `data/translations.json`。
2. 如果文件不存在，自动加载 `editor/sample_translations.json` 并弹窗提示；此时保存会询问是否写入 `data/translations.json`。
3. 如果文件损坏、JSON 格式错误或 `id` 重复：
   - 弹出错误提示；
   - 改为加载示例数据；
   - **不会自动覆盖原文件**，保存时强制“另存为”。
4. 保存前再次校验 `id` 唯一；校验失败则中止保存，原文件保持不变。

## 界面说明

### 顶部

- **搜索**：匹配 KEY、原文、机翻、人工译文、备注；输入停止 200ms 后自动筛选。
- **类型**：全部 / UI / 成就 / 对话。
- **文件**：`Localization`、`Achievements`、各对话场景等。
- **状态**：全部 / 机翻 / 已修改 / 已校对 / 待处理。
- **统计**：总数、已机翻、人工修改、已校对、待处理。
- **保存 / 导入 / 导出 / 重新加载** 按钮。

### 表格

列：`KEY`、`文件`、`原文`、`机翻`、`人工译文`、`状态`。

- 点击表头排序，再次点击切换正序/倒序。
- 支持多选、滚动、横向滚动。
- 双击行直接聚焦下方“人工译文”编辑框。
- 人工译文为空时，“人工译文”列显示机翻，并用 `〔机〕` 前缀 + 斜体标记；
  机翻也为空时显示原文，标记为 `〔原〕`。
- 表格分批插入（每批 500 行），万级词条也不会长时间卡住。

### 底部编辑区

- 原文、机翻只读。
- 人工译文多行编辑（`Tab` 可插入，`Ctrl+Z` 撤销）。
- 修改后切换到其他行或保存时自动写回内存，并自动把状态改为 `edited`（已修改）。
- 状态按钮可批量作用于所有选中行：机翻 / 已修改 / 已校对 / 待处理。
- “清空人工译文”会把该条恢复为使用机翻/原文回退。

### 快捷键

| 快捷键 | 功能 |
|---|---|
| `Ctrl+S` | 保存 `translations.json` |
| `Ctrl+F` | 聚焦搜索框 |
| `F2` | 聚焦人工译文 |
| `F5` | 重新加载数据 |
| `Esc` | 清除筛选 |

关闭窗口时如果有未保存修改，会询问是否保存。

## 保存行为

- 写回 `data/translations.json`，UTF-8、缩进 2、保留未识别字段和顶层字段。
- 原子写入：先写同目录临时文件，`fsync` 后用 `os.replace` 替换目标文件。
- 保存前校验所有 `id` 非空且唯一。
- 只修改词目的 `manual` / `status` 字段；`id`、`kind`、`file`、`key`、`line`、`source`、`machine`、`note` 以及额外字段均保留。

## 导入 / 导出

### 导出

默认输出到 `data/zhHans/`：

- `localization.csv`
- `achievements.csv`
- `dialog/<SCENE>_zhHans.yarn`

规则：

- 译文优先级：人工译文 → 机翻 → 原文（未翻译条目回退英文，避免游戏内空白）。
- CSV：
  - 有原始 CSV 时保留原始列/行，在最后一列追加或更新 `zhHans`；
  - 保持源文件全部语言列不变；
  - 自动补 `LANG_ZH` 行（`zhHans` 为 `简体中文`），位置紧随最后一个 `LANG_*` 行；
  - 输出 CRLF 换行。
  - 没有原始 CSV 时生成最小三列 `KEY,enUS,zhHans`。
- Yarn：
  - 以 `data/source/dialog/<SCENE>_enUS.yarn` 为模板，逐行替换 `@` 后的文本；
  - 支持游戏实际使用的 `§KEY@text` 前缀，也兼容旧文档的 `\x00\x00KEY@text`；
  - 支持无 KEY 前缀的续行（数据层 key 形如 `PREVKEY#cont`）；
  - 有原文时严格保持行/KEY 对应关系，不追加原文中不存在的行；
  - 多行人工译文保留为物理续行，`tools/build_mod.py` 会折回同一条对话；
  - 没有英文原文时才按词条生成 `§KEY@text` 文件。
- “导出到指定目录...”会直接把文件写入所选目录。

### 导入

支持两种入口：

- **从 data/zhHans 导入全部**：读取 `localization.csv`、`achievements.csv`、`dialog/*.yarn`。
- **从文件导入 CSV/Yarn**：手动选择文件。

规则：

- CSV 必须包含 `KEY` 和 `zhHans` 列（列名大小写不敏感）。
- Yarn 只接受 `*_zhHans.yarn` 或无语言后缀的文件；避免把 `_enUS` 英文误当译文导入。
- 导入值写入 `manual`，并标记 `reviewed`。
- 如果导入文本与原文相同（导出时的英文回退），会跳过，避免把英文冻结成“人工译文”。
- 导入后只修改内存，仍需 `Ctrl+S` 写入 `translations.json`。

## 测试

核心逻辑测试（不创建 GUI 窗口）：

```powershell
python -m unittest discover -s .build\editor_test -p "test_*.py" -v
```

GUI 冒烟测试（会创建一个隐藏的 Tk 窗口，验证真实控件交互）：

```powershell
python .build\editor_test\gui_smoke.py
```

`python -m py_compile editor\translator_editor.py` 也应通过。

测试覆盖：数据加载/损坏保护、搜索与过滤、排序、统计、原子保存与未知字段保留、重复 id 拒绝、CSV/Yarn 导出、`§` 与续行、CSV/Yarn 导入、导出再导入、12000 条性能、真实 `data/` 数据集成。

## 文件

- `editor/translator_editor.py`：单文件入口，包含数据层、导出/导入逻辑与 Tkinter GUI。
- `editor/sample_translations.json`：64 条示例数据，覆盖 UI / 成就 / 对话三种 kind。
- `editor/README.md`：本文件。
- `.build/editor_test/`：无界面测试、GUI 冒烟测试、示例生成脚本（开发辅助）。

## 已知限制 / 风险

- 只处理 `zhHans` 列，不负责其他语言的回填。
- CSV 会重新序列化（引号/换行由 `csv` 模块决定），内容语义不变，但不是逐字节复制原文件。
- 多行人工译文会让导出 Yarn 的物理行数增加；KEY 数量与顺序仍与英文一致，`build_mod` 会折叠续行。
- 导入会把非原文值视为人工译文并标记 `reviewed`；正式校对前建议人工复核。
- 编辑器不负责机器翻译，也不会自动修改 `machine` 字段。
- 如果其他子任务正在同时改写 `data/translations.json`，请先保存/关闭再让编辑器重新加载，避免以旧内存覆盖新数据。
- 当前示例数据只用于演示和测试，不是正式翻译内容。
