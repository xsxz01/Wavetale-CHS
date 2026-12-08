# 数据提取与机器翻译笔记（数据/翻译子任务）

工作目录：`D:\Workspace\Wavetale_chs`
游戏目录：`D:\Program Files (x86)\Steam\steamapps\common\Wavetale`
脚本：`tools/extract.py`（提取 + translations.json）、`tools/translate.py`（机翻 + 导出 `data/zhHans/**`）

---

## 1. 统计总览

| 项目 | 数量 |
|---|---|
| `ui`（Localization，含新增 `LANG_ZH`） | 885 |
| `achievement`（Achievements） | 94 |
| `dialog`（10 个场景 Yarn 的英文行） | 1938 |
| **entries 合计** | **2917** |
| 唯一原文（去重后实际请求数） | 2757 |
| 机翻成功 / 失败 | 2757 / 0（4 条瞬时失败已重试成功） |

对话按场景：

| 场景 | 行数（entries） | 其中续行 |
|---|---|---|
| CANDLEHILL | 277 | 0 |
| DANDELION | 136 | 0 |
| FLOWERING | 181 | 0 |
| MISC | 217 | 4 |
| NEEDLEPRICK | 179 | 0 |
| NIGHTORCHARD | 251 | 0 |
| PLAZA | 357 | 2 |
| SLEEPY | 330 | 0 |
| TEST | 5 | 0 |
| TESTYARN | 5 | 0 |

`data/source/**` 与游戏内 `TextAsset.m_Script` **字节级一致**（sha256 校验通过，含 CRLF、UTF-8、BOM 无）。

---

## 2. 提取实现要点

### 2.1 TextAsset

`UnityPy 1.25.3`：`UnityPy.load(resources.assets)` -> 遍历 `obj.type.name == "TextAsset"` -> `obj.read()`。
`m_Script` 已经是 `str`（UnityPy 内部 `utf-8` + `surrogateescape` 解码），写文件时用
`encoding="utf-8", errors="surrogateescape", newline=""`，保证字节还原。

注意：`m_Script` 里的换行是 `\r\n`；文件末尾也有一个 `\r\n`（最后是一个空行），全部原样保留。

### 2.2 对话行前缀其实是 `§`（U+00A7），不是 `\x00\x00`

`docs/TECH_NOTES.md` 记录的行前缀写作 `\x00\x00`，但实际资源里每行开头是 **一个 U+00A7 字符
（UTF-8 字节 `C2 A7`，即 `§`）**，例如：

```
§DANDELION_BainePunReaction_010_EN@Not too bad, eh?\r\n
```

提取/导出时前缀原样保留（导出只替换 `@` 之后的内容），因此不会破坏游戏读取。
如果后续打包子任务要按 `\x00\x00` 处理，请以 `data/source/dialog/*.yarn` 的实际内容为准。

### 2.3 CSV 记录切分

`Localization` / `Achievements` 是标准 CSV：`KEY` 不加引号，其余字段加双引号（空值写 `""`）。
其中 **5 条记录**（`MISC_FREEPLAYDESC`、`MISC_FREEPLAYHEADER`、`MISC_MAINOVER`、`MISC_QUESTSTOP`、
`MISC_THANKS`）的 `itIT` 字段内部含有 `\r\n`（引号内的跨行字段），因此不能简单按行切。

`extract.split_csv_records()` 用引号感知的扫描器切记录，导出时只在**记录末尾追加** `,"<中文>"`
（以及表头追加 `,zhHans`），所以原有 19 列内容逐字节不变。

`csCZ / huHU / nlNL / plPL / skSK` 这几个空桩语言列原样保留，未做任何填充。

### 2.4 Yarn 结构

- 正常行：`§` + `KEY` + `@` + 文本
- 续行（**6 行**，没有 `KEY@` 前缀的纯文本，游戏里属于上一句对话的延续）：
  - `PLAZA`：`...`、`then, you would have known true horror.`
  - `MISC`：`Back to work.`、`So don’t buy green bananas!`、`Why would I want bananas?`、
    `Full of stiffs, of course, but still very nice.`
- 空行（文件末尾）保持为空行

续行也需要翻译（否则游戏里会残留英文），但它们没有 KEY，所以 id 的 key 用
`<上一行KEY>#cont`、`<上一行KEY>#cont2`……，例如：

```
dlg:PLAZA:PLAZA_CordeliaFreed_010_EN#cont:0
```

导出时这些行整行替换为中文（不带前缀、行数不变）。

---

## 3. `data/translations.json`

严格遵循 `docs/DATA_SCHEMA.md`：

- `id`：
  - `ui:<KEY>`、`achv:<KEY>`
  - `dlg:<SCENE>:<KEY>:<行序号>`（`行序号` 是同一 KEY 的第几次出现，实际数据里同一个 KEY 不重复，基本全是 `0`）
- `status`：提取后默认 `machine`；机翻失败的条目回填时置为 `todo`（`machine` 留空）
- `manual` 永远由人工/编辑器写入，脚本不会覆盖
- `extract.py` 重跑时按 `id` 合并：原文未变则保留 `machine/manual/status/note`；原文变化则丢弃旧机翻
  （保留 `manual`）。

---

## 4. 机器翻译

- 端点：
  - 主：`https://translate.googleapis.com/translate_a/single?client=gtx&sl=en&tl=zh-CN&dt=t&q=...`
  - 回退：`https://clients5.google.com/translate_a/t?client=dict-chrome-ex&sl=en&tl=zh-CN&q=...`
    （主端点返回 429 时自动切换；实测 `translate_a/single` 会被整段 IP 限流 ~30 分钟以上，
    `clients5` 仍然可用，返回格式是 JSON 字符串数组，按顺序拼接）
- 代理：启动时先探测直连（5s 超时），不可用则切到 `HTTPS_PROXY/HTTP_PROXY` 环境变量，
  都没有时默认 `http://127.0.0.1:10801`。运行中直连连续失败 2 次也会自动切代理。
  （本机实测：直连超时，`http://127.0.0.1:10801` 可用。）
- 并发/限速：默认 4 线程，全局最小请求间隔由 `--rate`（默认 2 次/秒）控制；
  单条最多 6 次重试（指数退避 + 抖动），HTTP 400/413 不重试。
- 429 处理：触发后全局暂停 20s，连续触发翻倍（20/40/80/160/300s 上限），并切到 `clients5` 端点。
  本次全量运行时主端点在使用约 1600 次请求后被限流，切换后继续跑完，没有丢数据。
- 缓存：`data/.cache/translate.json`，key = `sha256(源文本)`，value = 最终中文（已还原标记）。
  每 25 条原子落盘一次，支持中断续跑（重跑只请求缓存里没有的原文）。
- 失败清单：`data/.cache/mt_failures.json`（源文本 -> 错误信息）；失败条目 `machine=""`、`status="todo"`。
- 占位符/标记保护（`translate.mask_text()`）：
  - `<...>`（如 `<action=Attack>`、`<X>`）、`{...}`（如 `{0}`）、`[[...]]`
  - 字面量 `\n`、`\r`、`\t`（两个字符的反斜杠序列）以及真实换行/制表符
  - NUL 字符
  - 替换为 `{x0}`、`{x1}` 令牌再送翻译，回来后校验"每个令牌恰好出现一次"再还原；
    校验失败则退化为"按标记切分、只翻译纯文本片段再拼回"。CSV/对话里没有 `{}` 与 `[[...]]`，
    只有 UI 36 条、成就 4 条含 `<...>` 标记，均已正确处理。

### 机翻结果（全量）

- 先跑 100 条唯一原文做样本验证（CSV/Yarn 解析 + 端点 + 标记保护），确认无误后全量。
- 唯一原文 2757 条，全部拿到译文；`translations.json` 中 2917 条全部 `status="machine"`，`todo` 为 0。
- 全量第一次跑到 1625 条时主端点开始 429（同机另一个 24 线程的进程也在打同一端点，加剧了限流），
  已终止并按上面的冷却 + `clients5` 回退继续；另有 4 条因瞬时空响应记为失败，重跑一次全部成功。
- 缓存条数 2757（`data/.cache/translate.json`）。

---

## 5. 导出 `data/zhHans/**`

- `localization.csv` / `achievements.csv`：原表头 + `,zhHans`（**加在最后一列**，打包器按表头查找）；
  每行原始 19 列逐字节不变，末尾追加 `,"中文"`。
- `Localization` 追加一行 `LANG_ZH`（插在最后一个 `LANG_*` 行之后）：
  - `enUS` 列 = `Chinese (Simplified)`
  - `zhHans` 列 = `中文（简体）`（机翻结果，编辑器里可改成「简体中文」）
  - 其余语言列留空
- `dialog/<SCENE>_zhHans.yarn`：行数、`§KEY@` 前缀、`@`、`\r\n`、空行与英文源文件严格一致，
  只替换 `@` 之后的文本；空文本保持空。
- 取值优先级：`manual` → `machine` → 原文（原文兜底只发生在机翻失败/空源文本时，避免游戏里出现空字符串）。

---

## 6. 失败条目

失败条目会写进 `data/.cache/mt_failures.json`，并在 `translations.json` 里表现为
`machine=""`、`status="todo"`。重跑 `python tools/translate.py` 会自动重试（缓存里没有的才会请求）。

复查失败条目：

```powershell
python -c "import json;d=json.load(open(r'data/translations.json',encoding='utf-8'));print(sum(1 for e in d['entries'] if e['status']=='todo'))"
```

当前失败：0（2917 条全部 `status="machine"`）。

---

## 7. 如何重跑

```powershell
cd D:\Workspace\Wavetale_chs

# 1) 重新提取原始文本 + 重建 translations.json（保留已有译文/人工编辑）
python tools/extract.py

# 2) 只翻译缺的（缓存命中会自动跳过），完成后自动导出
python tools/translate.py

# 只翻译前 100 个唯一原文（取样验证）
python tools/translate.py --limit 100

# 只导出（不请求网络）
python tools/translate.py --export-only

# 只导出（不请求网络，人工译文改完用它刷新 data/zhHans/**）
python tools/translate.py --export-only

# 需要重新机翻（例如源文本变了、或想换一批译文）：加 --force 覆盖 machine
python tools/translate.py --force
```

常用参数：`--workers N`、`--rate 每秒请求数`、`--timeout 秒`、`--kinds ui,achievement,dialog`、`--proxy URL`、`--force`。

---

## 8. 验证记录

- `data/source/**` 12 个文件与游戏内 `TextAsset.m_Script` sha256 完全一致（含 `\r\n`、末尾换行）。
- Yarn 导出结构校验（逐场景）：

  | 场景 | 行数 | 其中空行 | 结果 |
  |---|---|---|---|
  | CANDLEHILL | 278 | 1 | 前缀/KEY/行数一致 |
  | DANDELION | 137 | 1 | 一致 |
  | FLOWERING | 182 | 1 | 一致 |
  | MISC | 218 | 1 | 一致（含 4 条续行） |
  | NEEDLEPRICK | 180 | 1 | 一致 |
  | NIGHTORCHARD | 252 | 1 | 一致 |
  | PLAZA | 358 | 1 | 一致（含 2 条续行） |
  | SLEEPY | 331 | 1 | 一致 |
  | TEST / TESTYARN | 6 | 1 | 一致 |

  `§KEY@` 前缀逐行相同；没有空文本被填成非空（也没有非空被清空）。
- CSV 导出：`localization.csv` 884 → 885 行（多 `LANG_ZH`），`achievements.csv` 94 → 94 行，
  两者都是 20 列，原始 19 列逐字段与源文件一致，`zhHans` 列无空值。
- `translations.json`：2917 条 id 唯一、字段齐全；`status` 全部 `machine`，`todo` 为 0；
  `machine == source` 只有 7 条纯省略号 `...`（翻译结果本身就是 `...`）。
- 抽查：

  ```
  DANDELION  §DANDELION_BainePunReaction_010_EN@Not too bad, eh?
          -> §DANDELION_BainePunReaction_010_EN@还不错吧？

  PLAZA      §PLAZA_CordeliaFreed_010_EN@Klemens? Klemens?! 
          -> §PLAZA_CordeliaFreed_010_EN@克莱门斯？克莱门斯？！

  MISC       Back to work.        (续行)
          -> 返回工作岗位。
  ```

  样例 CSV 行（`achievements.csv`）：`ACHI_ABOUTTIME | Its A-Boat Time => 乘船时间到了`，
  `localization.csv`：`AREA_ORCHARD | Night Orchard => 夜果园`。
- 重跑幂等性：`extract.py` 重跑后 2917 条译文全部保留（`entries_preserved=2917`），
  `translate.py --export-only` 导出的 12 个文件 sha256 不变。

---

## 9. 产物清单

```
data/source/localization.csv
data/source/achievements.csv
data/source/dialog/<SCENE>_enUS.yarn            (10 个, 字节级与游戏内一致)
data/translations.json                          (2917 条)
data/zhHans/localization.csv                    (885 行 + LANG_ZH, 20 列)
data/zhHans/achievements.csv                    (94 行, 20 列)
data/zhHans/dialog/<SCENE>_zhHans.yarn          (10 个)
data/.cache/translate.json                      (MT 缓存, 2757 条)
data/.cache/translate_run*.log                  (全量运行日志)
data/.cache/mt_failures.json                    (失败清单, 仅在本次有失败时生成)
```
