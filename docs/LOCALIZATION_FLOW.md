# Wavetale 简体中文汉化 — 本地化流程验证报告

> 目标：回答“只改 CSV/资源够不够、在哪些点上会失败”，并给出打包器必须做的修改清单。
> 方法：IL2CPP 逆向（Il2CppDumper `dump.cs` + capstone 反汇编 `GameAssembly.dll`，RVA/VA 以 dump.cs 为准，
> `VA = 0x180000000 + RVA`）＋ UnityPy 读原始资源。凡能反汇编确认的标 **【已确认】**；
> 只能推断或依赖运行时的标 **【待实测】**。
>
> 复现脚本（只读分析，未改任何游戏文件）：
> - `.build/research/disasm.py` — RVA→反汇编（pefile + capstone）
> - `.build/research/ann.py` — 反汇编时自动标注 `call` 目标方法名、`ldstr` 字符串字面量
> - `.build/research/langcodes.py` — 解析 GetLanguageCode / GetLanguageCodeStadia 的跳转表
> - `.build/research/scan_menu.py` / `items2.py` — 读 level3 的 MenuSelection 项
> - `.build/research/rm.py` — 读 globalgamemanagers 的 ResourceManager 容器
>
> **本报告纠正了 TECH_NOTES.md 中的 3 处错误，见 §9。**

---

## 0. 结论速览（先看这段）

| # | 结论 | 证据等级 |
|---|---|---|
| 1 | `Chinese_Simplified = 13` 的代码字符串确为 **`zhHans`**；其余 26 个枚举值的代码见 §1 全表 | 已确认（跳转表逐项解析） |
| 2 | CSV **完全按表头动态识别语言**；新增 `zhHans` 列会自动出现在 `GetLanguages()` 里，无需改任何代码 | 已确认 |
| 3 | **但 `zhHans` 不能用于对话脚本**：`Game.ParseDialogScriptLangCode` 硬编码取文件名的**最后 4 个字符**。`DANDELION_zhHans` 会被识别成 `"Hans"`，而查找键是 `"zhHans"` → **对话脚本变空，游戏内对白完全没有文字（不是回退英文）** | 已确认（反汇编 + 调用链） |
| 4 | 语言选择菜单**不是**由 `GetLanguages()` 生成，而是 `level3` 里**静态摆好的 13 个 MenuSelection**（文本语言）+ 5 个（语音语言），每项 `language` 字段是硬编码枚举。只加 CSV 列 **不够** | 已确认（资源对象） |
| 5 | `GamePlatformSettings.supportedLanguages` 与语言菜单无关（Steam 资产只有 `[1,7]`，但菜单有 13 项；且找不到读取该数组的代码）。追加 13/16 是“无害保险”，不是必需 | 已确认资产值；无读取点=高置信推断【待实测】 |
| 6 | `LocalizeText.fontAsset` 只在**语言切换时**生效，启动时不设置字体；字体实际来源 = 各 `TMP_Text.m_fontAsset` + `TMP_Settings.m_fallbackFontAssets`。现有 fallback 只有拉丁字体，**必须补中文字体，否则全 UI 豆腐块** | 已确认（反汇编） |
| 7 | Yarn 行首不是 `\x00\x00`，而是 **`§`（U+00A7，UTF-8 `C2 A7`）**，它是**记录分隔符**；文本里出现 `§` 会截断该行 | 已确认（反汇编 + 原始字节） |

> **对当前 `dist/gamefiles` 的警告**：现有打包产物把对话资源命名成 `*_zhHans` 并改了 ResourceManager key。
> 这条链在运行时会在 `"Hans"` 下建条目，而查表用 `"zhHans"`，结果 `DialogManager` 拿到一个**空 DialogScript**，
> 所有对白行都取不到文本。必须先按 §8 的方案改造（推荐方案 B：4 字符代码槽 `zhTW`）再继续打包。

---

## 1. Q1 — 语言代码字符串

### 1.1 `SystemLanguageExt.GetLanguageCode`

- 类：`ZP.SystemLanguageExt`（TypeDefIndex 10569）
- 方法：`public static string GetLanguageCode(SystemLanguageDetailed language)`
- **RVA `0x1A7D9F0`**（VA `0x181A7D9F0`）
- 实现：`switch` 编译成跳转表，表在 **RVA `0x1A7DBDC`**，27 个 32 位“相对镜像基址偏移”；
  每个 case 只做 `mov rax, [rip+slot]; ret`（slot 是字符串字面量用法槽，运行时填充）。
  用 `.build/research/langcodes.py` 把每个 case 的 slot 与 `stringliteral.json` 的地址对齐，得到**完整映射**：

| enum | 值 | 代码 | enum | 值 | 代码 |
|---|---|---|---|---|---|
| Unknown | 0 | *（走 default）* | Russian | 15 | `ruRU` |
| English_US | 1 | `enUS` | Taiwanese | 16 | `zhTW` |
| English_UK | 2 | `enGB` | Arabic | 17 | `ar` |
| French_France | 3 | `frFR` | Turkish | 18 | `trTR` |
| French_Canada | 4 | `frCA` | Polish | 19 | `plPL` |
| Spanish_Spain | 5 | `esES` | Dutch | 20 | `nlNL` |
| Spanish_LatinAmerica | 6 | `esLA` | Swedish | 21 | `svSE` |
| German | 7 | `deDE` | Norwegian | 22 | `noNO` |
| Italian | 8 | `itIT` | Danish | 23 | `daDK` |
| Japanese | 9 | `jaJP` | Finnish | 24 | `fiFI` |
| Portuguese_Portugal | 10 | `ptPT` | Czech | 25 | `csCZ` |
| Portuguese_Brazil | 11 | `ptBR` | Hungarian | 26 | `huHU` |
| Korean | 12 | `koKR` | Slovak | 27 | `skSK` |
| **Chinese_Simplified** | **13** | **`zhHans`** | | | |
| Chinese_Traditional | 14 | `zhHant` | | | |

- 代码格式统一为 **`<语言><地区>` 的 4 字符**（BCP-47 压缩形式），只有 `ar` 是 2 字符；
  **`zhHans` / `zhHant` 是仅有的两个 6 字符代码 —— 这正是对话系统踩雷的根源（§4）**。
- `Unknown(0)` 与越界值走 default 分支：`xor eax,eax; ...; ret`，即返回 **null**（`rax=0`）。
- `GetLanguageCodeStadia`（RVA `0x1A7DC50`，表 `0x1A7DE3C`）用 BCP-47：`en-US`、`zh-Hans`、`zh-Hant`…
  **该函数不参与 CSV 与对话解析**（只用于 Stadia 平台上报）。

### 1.2 反向映射 `PlatformHelper.FromCountryCode`

- `ZP.PlatformHelper.FromCountryCode(string code)`，**RVA `0x8D28A0`**
- 先 `ComputeStringHash` 分桶，再 `String.Equals(a,b)`（默认序数比较，**大小写敏感**）。
- 已确认 `zhHans → 13`（slot `0x27F5038`，`mov eax,0xd`）、`zhHant → 14`、`zhTW → 16`、`nlNL → 20` …
  未命中一律返回 **0（Unknown）**（RVA `0x8D3118`: `xor eax,eax; ret`）。
- **CSV 表头里的语言列名就是喂给这个函数**，所以列名必须与上表完全一致（含大小写）；
  拼错/大小写不符不会报错，只会把该列识别成 `Unknown(0)`。

---

## 2. Q2 — CSV 加载是否完全动态？

### 2.1 调用链

```
LocalizationManager..ctor(SystemLanguageDetailed)        RVA 0x8D1280
  ├─ new string[0] / new SystemLanguageDetailed[0] / new Dictionary<,>
  ├─ Resources.Load<TextAsset>("Localization")           RVA 0x8D1750 (LoadDictionary)
  │    rcx = 字面量 "Localization"(slot 0x2806000), rdx = typeof(TextAsset)
  ├─ LocalizationHelper.LoadCSV(asset, ref dict, ref codes, ref languages)  RVA 0x8D0A30
  └─ 失败时打日志并 fallback enUS（`LOCALIZATION: Failed to initialize with language "{0}", defaulting to enUS`）
```

- `LocalizationManager.LoadCSV(TextAsset)` **RVA `0x8D1840`** 只是把三个字段按引用传给 Helper：
  `ref dictionary = this+0x28`、`ref languageCodes = this+0x18`、`ref languages = this+0x20`。
- `LocalizationManager.GetLanguages()` **RVA `0x2F3EF0`** 的函数体只有两条指令：
  `mov rax, [rcx+0x20]; ret` —— **直接返回 CSV 解析出的 `languages` 数组，没有任何白名单/过滤**。
  （注意：该 RVA 被 IL2CPP 与其它“返回 0x20 字段”的 getter 合并，所以“谁调用它”无法靠调用点统计。）

### 2.2 `LocalizationHelper.LoadCSV` 的实际流程（反汇编 0x8D0A30）

1. `values = asset.text` → `ByteReader.ReadCSV()` 逐行读（`ByteReader` 是游标式，每次返回一行的字段 `List<string>`）。
2. 取**第一行**做表头校验：
   - `if (values.Count < 2) return false;`
   - **`if (values[0] != "KEY") return false;`** ← 字面量 `"KEY"`（slot `0x2818020`，内联比较）
3. `languageCodes = new string[header.Count-1]`；`languages = new SystemLanguageDetailed[header.Count-1]`；
   对 `i in 1..header.Count-1`：
   - `languageCodes[i-1] = header[i]`
   - `languages[i-1] = PlatformHelper.FromCountryCode(header[i])`
4. 之后的每一行：`AddCSV(values, dictionary)`（RVA `0x8D0E00`）
   - `if (values.Count < 2) return;`（少于 2 列的行被忽略）
   - `var arr = new string[values.Count-1]; arr[0..] = values[1..];`
   - **`dictionary[values[0]] = arr;`**（索引器赋值 → 重复 KEY 后者覆盖前者）
5. 表头行本身也会走 `AddCSV`，于是 **`dictionary["KEY"] = 全部语言代码**。
   §3 的 `SelectLanguageWithCode` 正是靠 `dictionary["KEY"]` 来找列号的。

### 2.3 结论与坑

| 问题 | 结论 |
|---|---|
| 新增 `zhHans` 列会自动进 `GetLanguages()` 吗？ | **会**。完全按表头动态生成，无代码/资源白名单。 |
| 列顺序有影响吗？ | 没有。`languages[i]` 与 `languageCodes[i]` 同序，`Localize` 用 `selectedLanguageIndex` 取同一列。 |
| 大小写有影响吗？ | **有**。`FromCountryCode` 用 `String.Equals` 序数比较；`zhhans` → Unknown(0)。 |
| 列名拼错会怎样？ | 不报错。`languages[i]=Unknown(0)`，该列仍可被 `SelectLanguageWithCode` 命中（按字符串），但它**不是**合法的“当前语言”枚举，`language` 属性会返回 0，`LocalizeText` 的语言切换逻辑可能异常。 |
| 空列/空单元格 | `Localize(key, idx)`（RVA `0x8D1D00`）在 `idx==-1`、`debugForceReturnKey`、键不存在、`idx>=arr.Length`、或单元格为空串时**都返回 key 本身**。所以留空的 `zhHans` 单元格 = 屏幕上显示 `MENU_PLAY` 这类 key 名，**不会崩**。 |
| 某行少几列 | 该行数组更短，尾部语言取到越界 → 返回 key（不抛异常）。 |
| 某行多几列 | 多余值被存进数组但永远取不到（不会报错）。但注意：这种行会让 `dictionary["KEY"]` 的列数与其它行不一致——`SelectLanguageWithCode` 扫的是 `dictionary["KEY"]`，所以只有**表头行**的列数决定语言索引。 |
| 首列不是 `KEY` | `LoadCSV` 直接返回 false → 整个本地化系统不可用（UI 全显示 key）。若 BOM 未被 `TextAsset.text` 去掉，首字段会变成 `"\uFEFFKEY"` → 同样失败。**统一要求 CSV 无 BOM**【待实测：Unity 的 TextAsset.text 是否已去 BOM】。 |
| 表头只有 1 列 | `values.Count < 2` → false。 |

### 2.4 CSV 解析器（`ByteReader.ReadCSV`，RVA `0x75B320`）

- 分隔符 `,`；支持双引号包裹；`""` 视为一个字面引号（0x75B52A 分支）；`\"` 也是转义（0x75B4C7 检查 `0x5C` 后要求下一字符是 `0x22`）。
- 引号内的换行会导致**续行拼接**（0x75B453 读下一行再 `String.Concat`），但会把 `\n` 做 `Replace`。
- `ReadLine(skipEmptyLines: true)` → 空行被跳过。
- 行内 `\n` 会被 `Replace`（字面量 slot 指向 `"\n"`）。
- **建议**：与原始文件保持一致（UTF-8 无 BOM、CRLF、单元格内不换行、KEY 唯一、`"` 只在必要时用且成对）。

---

## 3. Q3 — 语言页如何枚举语言

### 3.1 `LanguagePage`（level3，GameObject `LanguageSettings_Pf`，MonoBehaviour pathID **58528**，脚本 pathID 443）

```
fields: written(TMP_Text)@0x38, spoken(TMP_Text)@0x40, languageKeys(LanguageKey[])@0x48
struct LanguageKey { SystemLanguageDetailed language@0x0; string localizationKey@0x8; }  // 16 字节
```

- `Open(bool resetSelected)` **RVA `0x3F7AA0`**
  ```
  MenuPage.Open(resetSelected);
  UpdateLanguage(App.localization.language, this.written);        // 文本语言
  UpdateLanguage(SettingsManager.settingsData.spokenLanguage, this.spoken); // 语音语言（SettingsData@0x30）
  ```
- `UpdateLanguage(SystemLanguageDetailed language, TMP_Text text)` **RVA `0x3F7B90`**
  ```
  for (i in languageKeys) if (languageKeys[i].language == language) {
      text.text = App.localization.Localize(languageKeys[i].localizationKey, selectedLanguageIndex);
      return;
  }
  // 未命中：box(language).ToString() → 显示枚举英文名（如 "Chinese_Simplified"）
  ```
  实测反汇编中未命中分支 = `il2cpp_codegen_box(SystemLanguageDetailed)` + 虚调用 `ToString()`（0x3F7CD8 的 switch 把枚举值原样塞进 box）。
- **已确认** level3 原始 `languageKeys` 为 **13 项**，内容（按序列化顺序）：
  `(1,LANG_EN) (7,LANG_DE) (23,LANG_DK) (5,LANG_ES) (24,LANG_FI) (3,LANG_FR) (8,LANG_IT) (9,LANG_JP) (12,LANG_KR) (22,LANG_NO) (10,LANG_PT) (15,LANG_RU) (21,LANG_SE)`
  （`.build/test/level3` 和 `dist/gamefiles/level3` 里已是 14 项、末尾 `(13,LANG_ZH)`，是本项目自己加的。）

### 3.2 `MenuPage.Next/Previous` 与语言无关

- `MenuPage.Next` **RVA `0x409E60`**、`Previous` **RVA `0x409F50`**：
  只在 `menuItems`（字段 0x20）数组里按 `currentIndex`(0x2C) 前后移动，
  跳过 `menuItems[i]` 上一个虚方法返回 false 的项（可用性判断），然后 `Select(index)`。
  **不涉及任何 SystemLanguageDetailed / GetLanguages。**

### 3.3 真正的语言列表 = 场景里的静态菜单项（已确认）

在 `level3` 里扫描 `MenuSelection`（脚本 pathID 2622）的 `_itemAction`：

| 父页面 (pathID) | GameObject | 项数 | `_itemAction` | `language` 值 |
|---|---|---|---|---|
| **59133** | `TextPage_Pf` | **13** | 22 (`SetTextLanguage`) | 1,3,5,7,8,9,10,12,15,21,22,23,24 |
| **59084** | `AudioLanguagePage_Pf` | **5** | 23 (`SetSpokenLanguage`) | 1,3,5,7,8 |

- `_itemAction` 枚举（`MenuSelection.MenuItemAction`）里：`SetTextLanguage = 22`、`SetSpokenLanguage = 23`。
- `MenuSelection.DoItemAction` **RVA `0x40AB20`** 中对应分支：
  - **case 22**：`SettingsData.textLanguage = this.language(0x48)`；
    `if (App.localization.language != this.language) App.localization.SelectLanguage(this.language)`；
    然后 `SettingsManager.SetDirty()` + `SaveSettings()`（0x70F850）。
  - **case 23**：`SettingsData.spokenLanguage = this.language`；`DialogManager.SetSpokenLanguage(...)`；同样保存。
- `LocalizationManager.SelectLanguage` **RVA `0x8D1870`**：`SelectLanguageWithCode(GetLanguageCode(language))`。
- `SelectLanguageWithCode` **RVA `0x8D1930`**：
  `selectedLanguageIndex = -1;`
  `if (!dictionary.TryGetValue("KEY", out codes)) return false;`
  在 `codes[]` 里**序数比较**找等于 `langCode` 的下标 → `selectedLanguageIndex = i`，触发 `onLanguageChanged`；找不到返回 false（语言不变）。
- `LocalizationManager.language`（getter **RVA `0x8D1190`**）= `languages[selectedLanguageIndex]`
  —— 也就是说**“当前语言枚举”是 CSV 表头经 `FromCountryCode` 解析出来的值**，不是 UI 项里的枚举。
  （这很重要：若 CSV 列名是 `zhTW`，即使 UI 项写 13，选中后 `language` 也会变成 16。）

### 3.4 回答

| 问题 | 结论 |
|---|---|
| 语言页用 `GetLanguages()` 还是固定数组？ | **都不用**。用场景里静态摆放的 13 个 MenuSelection；`languageKeys` 只用于页头“Written/Spoken”文字的显示名查找。 |
| 只追加 CSV 列够吗？ | **不够**。菜单里没有 `language=13/16` 的项，玩家选不到；且 `LocalizeText` 也不会切到该语言。 |
| 追加 `languageKeys` 项必要吗？安全吗？ | **安全**（纯数组追加，已验证可保存/重读）；**必要**，否则页头显示英文枚举名 `Chinese_Simplified`。但它**不解决“可选”问题**。 |
| Written/Spoken 两行分别如何工作？ | Written = `LocalizationManager.language`（CSV 文本语言）；Spoken = `SettingsData.spokenLanguage`（音频语言，独立于文本，受 `DialogSettings.spokenLanguageOptions.supportedSpokenLanguages` 限制）。**因此可以“中文字幕 + 英文语音”。** |

---

## 4. Q4 — 对话脚本如何加载（本报告最关键的部分）

### 4.1 `Game.LoadDialogScripts` — 不是 `LoadAll`

- `Game.LoadDialogScripts()` **RVA `0x391290`**（`private Dictionary<string, DialogScript>`，非协程）
- 反汇编逻辑：
  ```
  var dict = new Dictionary<string, DialogScript>();
  foreach (path in setupData.dialogSettings.scriptPaths) {        // Game+0x68 → .dialogSettings(0xB8) → .scriptPaths(0x60)
      var req = Resources.LoadAsync(path, typeof(TextAsset));      // RVA 0x18157C070
      TextAsset ta = req.asset as TextAsset;
      if (ta == null) continue;
      string key = ta.name.Substring(ta.name.Length - 4, 4);       // ← ParseDialogScriptLangCode 已内联
      if (!dict.TryGetValue(key, out var script)) { script = new DialogScript(); dict[key] = script; }
      script.AddFromText(ta);
  }
  ```
- `Game.ParseDialogScriptLangCode(string)` **RVA `0x391670`** 单独存在（未被调用，已内联），函数体就是：
  ```c
  return scriptName.Substring(scriptName.Length - 4, 4);   // edx = len-4, r8d = 4 → String.Substring(start,len)
  ```
  （`String.Substring` 在 RVA `0x1086520`，反汇编确认 `ebx=edx=startIndex`、`edi=r8d=length`、并校验 `startIndex+length<=Length`。）
- **`DialogSettings.scriptPaths`**（`DialogSettings` 资产在 **`sharedassets0.assets`，pathID 7904**；
  注意：用 `DialogSettings` 的 typetree 去扫 `resources.assets` 会命中 46 个**假阳性**（字节长度碰巧匹配、`scriptPaths` 为空串），
  不要据此认为存在多个 DialogSettings；真实资产只有 7904 这一个，其原始字节里能直接读到 180 条 `DialogScripts/...`）：
  **180 条**，格式 `DialogScripts/<SCENE>_<code>`，10 场景 × 18 语言（`CANDLEHILL…TESTYARN` × `csCZ/daDK/deDE/enUS/esES/fiFI/frFR/huHU/itIT/jaJP/koKR/nlNL/noNO/plPL/ptPT/ruRU/skSK/svSE`）。

### 4.2 `DialogManager` 如何用这个字典

- `DialogManager.OnLanguageChanged(LocalizationManager)` **RVA `0x805200`**：
  ```
  string code = SystemLanguageExt.GetLanguageCode(localization.language);
  if (!scripts.TryGetValue(code, out script))
      script = new DialogScript();     // ← 空脚本！没有英文回退
  this.script = script;
  ```
- `DialogManager.ReloadDialogScripts(string langCode)` **RVA `0x805310`**：同上（找不到 → `new DialogScript()`）。
- 取行：`DialogScript.GetLine(id, index)`（RVA `0x80DAF0`）从 `entries[id]` 取；`entries` 的 key 是 Yarn 行里 `@` 前的部分。

### 4.3 ⇒ 结论

| 问题 | 结论 |
|---|---|
| 是 `Resources.LoadAll<TextAsset>("DialogScripts")` 吗？ | **不是**。逐个 `Resources.LoadAsync(path, typeof(TextAsset))`，path 来自 `DialogSettings.scriptPaths`（180 条）。**新增/重命名对话资源必须同步改 `DialogSettings.scriptPaths`**，否则根本不会被加载。 |
| 资源名如何解析语言代码？ | **只取最后 4 个字符**。`CANDLEHILL_enUS`→`enUS`；`CANDLEHILL_plPL`→`plPL`。 |
| 把资源名/key 改成 `_zhHans` 能识别吗？ | **不能**。得到 `"Hans"`；而查表键是 `GetLanguageCode(13)="zhHans"` → 不命中 → **空脚本（无任何字幕）**。 |
| 对话音频缺失会怎样？ | 文本走 `DialogScript`（Yarn），音频走 `DialogLine`(`clipAddressable`=行 id) + Addressables 音频包。没有中文音频 → 没有可播 clip；系统本身支持“无音频行”（`DialogLine.clipMode` 有 `DontUse`、`DialogLine.noAudioDisplayTime`、`DialogSettings.noAudioDialogDefaultDisplayDuration`），**应当是“只显示字幕”**。语音语言又是独立设置，所以可以保持英文语音。**【待实测：确认缺失 label/clip 时不会抛异常、不会卡住对话推进】** |

### 4.4 Yarn 文本格式（纠正 TECH_NOTES）

原始 TextAsset 字节（`CANDLEHILL_enUS` / `deDE` / `DANDELION_plPL` 均一致）：

```
C2 A7 43 41 4E 44 4C 45 48 49 4C 4C 5F ... 40 ...
  §   C  A  N  D  L  E  H  I  L  L  _  ...  @
```

即行首是 **`§`（U+00A7，UTF-8 = `C2 A7`）**，不是 `\x00\x00`。

反汇编证据：

- `DialogScript.Read` **RVA `0x80E250`**：循环读字符，**遇到 `0xA7` 就调用 `ReadLine`**（其余字符丢弃）→ `§` 是**记录分隔符**。
- `DialogScript.ReadLine` **RVA `0x80E370`**：跳过行首空白 → 累积字符直到 `'@'`(0x40) → 该串为 KEY（`TrimTrailingWhitespaces`）→ 若先遇到 `0xA7`/EOF 则整行作废。
- `DialogScript.ReadEntries` **RVA `0x80E690`**：`r12d = 0xA7`，读到 `§` 或 EOF 结束 → 文本里**出现 `§` 会被截断**。

⇒ 翻译/导出时必须：**保留行首 `§`、`@`、KEY 原样；正文中禁止出现 `§`；行尾 CRLF；UTF-8 无 BOM。**
（`data/source/dialog/*.yarn` 是文本文件，若导出时把 `§` 写成 `\x00\x00` 或去掉，整段对话都会解析失败。）

---

## 5. Q5 — `GamePlatformSettings.supportedLanguages` 限制什么？

- 类 `GamePlatformSettings : ScriptableObject`（TypeDefIndex 9514）只有一个字段：
  `public SystemLanguageDetailed[] supportedLanguages; // 0x18`
- **`SteamPlatformSettings` 类（TypeDefIndex 10722）里没有这个字段**（只有 `maxSaveSlotSizeInBytes`、`applicationId`）。
  TECH_NOTES 里说的“SteamPlatformSettings 的 supportedLanguages”其实是**资产名**叫 `SteamPlatformSettings` 的 `GamePlatformSettings` 对象。
- `sharedassets0.assets` 里的实际值（脚本 pathID 756 / TypeDefIndex 9514）：

| 资产 | pathID | supportedLanguages |
|---|---|---|
| DefaultPlatformSettings | 7923 | `[1]` |
| PS4PlatformSettings | 7925 | `[1]` |
| StadiaPlatformSettings | 7926 | `[1]` |
| **SteamPlatformSettings** | **7927** | **`[1, 7]`**（English_US, German） |
| SwitchPlatformSettings | 7928 | `[1, 7]` |
| XbonePlatformSettings | 7929 | `[1]` |

**判定：它不限制语言菜单。** 理由：
1. 语言页的 13 个项是场景里烧死的（§3.3），与这些数组无关；
2. 若 `[1,7]` 生效，Steam 版只会有英/德两种语言可选，与实机不符；
3. 用 capstone 全量扫描 `E8` 直接调用，找不到 `ExtraSettingsHolder<GamePlatformSettings>.Get`（RVA `0x139A650`）的调用点
   （该泛型方法很可能被内联，或经 MethodInfo 间接调用），**没有任何可静态定位的“读 supportedLanguages”代码**。
   → 「不生效」是**高置信推断**，标【待实测】。

**建议**：把 `SteamPlatformSettings.supportedLanguages` 追加 `13`（或方案 B 的 `16`）作为无害保险（万一某个平台层用它做默认语言选择）；
Switch/PS4 等资产不用动（我们只发 Steam 版）。

其它与“语言可用性”有关的列表：

- `DialogSettings.spokenLanguageOptions.supportedSpokenLanguages`（`List<SystemLanguageDetailed>`）：
  在 pathID 7904 的原始字节 offset 292 处读到 `int[5] = [1,5,3,7,8]` = **enUS, esES, frFR, deDE, itIT**
  （与 `AudioLanguagePage_Pf` 的 5 个项完全同集合）。
  → 只限制**语音**语言，`DialogManager.SanitizeSpokenLanguageOption`（RVA `0x805400`）会把它夹到合法值。
  中文不在其中 → 语音自动落到某个受支持语言（大概率 enUS），**正好实现“中文字幕+英文语音”**。
- `App.PlatformData.language`（0x18）由平台层 `ReportLanguage` 上报，`App.AtSetup`（**RVA `0x6A5F20`**）里
  `if (platformData.language != localization.language) SelectLanguage(platformData.language)`。
  **没有找到 `PlatformHelper.FromApplicationSysLanguage`（RVA `0x8D3C60`）的调用点**，即不按操作系统语言自动选；
  所以**只能靠菜单项或存档里的设置**切到中文。

---

## 6. Q6 — 字体最终用哪一个？

### 6.1 代码事实（已确认）

- `LocalizeText.Localize()` **RVA `0x3FF3A0`**：只做 `key → Localize() → CheckForActionPrompts() → textComponent.text = ...`，
  **完全没有碰字体**（`fontAsset` 字段 0x28 在该函数中未被读取）。
- `LocalizeText.OnLanguageChanged(LocalizationManager)` **RVA `0x4003C0`**：
  ```
  var fl = this.fontAsset;                       // 0x28
  if (fl == null) return;                        // ← 绝大多数物体走这里
  var font = fl.GetFont(localization.language);  // FontLanguage.GetFont 被内联
  this.textComponent.font = font;                // textComponent 0x40
  ```
- `FontLanguage.GetFont(SystemLanguageDetailed)` **RVA `0x38B730`**：在 `languages[]`（元素 16 字节 `{language, TMP_FontAsset font}`）
  线性查找，命中返回 font，否则返回 `defaultIndex` 指向的项。**但资源里没有任何 `FontLanguage` 实例**
  （TECH_NOTES 已确认，本次扫描 `sharedassets0` / `resources` 的 MonoBehaviour 名称也未发现）→ **这条路径永远不生效**。
- `LocalizeText.fontAsset` 在所有已检查的对象里都是 null（TECH_NOTES）→ **`OnLanguageChanged` 里的字体赋值从不发生**。

### 6.2 所以中文最终用哪个字体？

```
TMP_Text.m_fontAsset（各 UI 预制体自带，通常是 LiberationSans SDF 等拉丁字体）
   ↓ 缺字形时
TMP_Settings.m_fallbackFontAssets（resources.assets 的 "TMP Settings" pathID 1284）
   目前只有 LiberationSans SDF - Fallback（Dynamic，拉丁）
   ↓ 再缺
TMP 的 missing glyph（□ / 空白）
```

结论：**当前配置下中文一定显示不出来**（不是“可能缺字”，是“没有中文字体参与渲染”）。
必须做以下任一：

1. 给 `TMP_Settings.m_fallbackFontAssets` **追加一个包含简体中文的 TMP_FontAsset**（推荐，一次覆盖所有 TMP_Text，不动 1000+ 预制体）；
2. 或批量替换 UI 预制体里的 `m_fontAsset`（工作量大，容易漏）；
3. 或给关键物体挂 `FontLanguage` 资产并设置 `LocalizeText.fontAsset`（只对挂了 LocalizeText 的文本生效，且只在语言切换时刷新，
   启动时不会设置 → 需要在 `Localize()` 里也处理，做不到，故不推荐）。

### 6.3 关于 NotoSansJP / NotoSansKR

- `sharedassets0.assets` 中 `NotoSansJP-Regular SDF`(11621) / `NotoSansKR-Regular SDF`(11619) 是 **Static** 图集（TECH_NOTES 已确认，本次未推翻）。
- Static = 图集里只烘焙了构建时用到的字形；日文字体通常**不含**简体专用字形（说/门/车/见/体…），
  简体中文常用字覆盖**不可靠**；即使改用它们做 fallback，也会大量缺字。
- **结论：不要指望 NotoSansJP/KR。** 必须提供真正的简体字体（如 Noto Sans SC / 思源黑体）并生成 Dynamic 图集或预烘焙子集。
- 注意 `sharedassets0.assets.resS` 有 **678 MB**：如果字体补丁改/加了 Texture2D 图集数据，**`.resS` 也会变**，
  安装器必须同时处理 `.assets` 与 `.resS`（不能只发 `sharedassets0.assets`）。

---

## 7. Q7 — 其他容易踩的坑

1. **CSV**
   - 必须无 BOM、首格严格 `KEY`、KEY 唯一、CRLF、单元格内不换行、`"` 成对。
   - 空单元格 → 运行时显示 key 名（`Localize` 的兜底），不会崩。
   - 表头列名大小写必须与 `GetLanguageCode` 表一致。
2. **Yarn**
   - 行首 `§`（`C2 A7`）必须保留；正文禁止 `§`；`@` 前是 KEY；行尾 `\r\n`；UTF-8 无 BOM。
   - **注意 `DialogScript` 按 `§` 分段解析，一行一个记录**；缺 `§` 的行会被整段丢弃（不是“显示原文”）。
3. **`Resources.Load` 名称大小写**
   - `globalgamemanagers` 的 `ResourceManager.m_Container` key **全部小写**（`dialogscripts/candlehill_enus`、`localization`、`achievements`）。
   - 而 `DialogSettings.scriptPaths` 是混合大小写（`DialogScripts/CANDLEHILL_enUS`）且游戏能跑
     → 说明 `Resources.Load` 路径查找**大小写不敏感**（输入会被 lower）。
   - 但**为了不依赖这个行为**，打包器应统一写小写 key（`dialogscripts/<scene>_<code>` 全小写），
     并保持 `m_Name` 为 `<SCENE>_<code>`（因为 `m_Name` 决定对话字典 key，大小写会影响 `GetLanguageCode` 匹配！`_zhTW` ≠ `_zhtw`）。
4. **`globalgamemanagers` 保存格式**
   - 无扩展名 SerializedFile；`env.save(pack="none", out_path=...)` 会写出同名文件。
   - 旁边还有 `globalgamemanagers.assets.resS`（18 MB），**不要漏拷/覆盖**。
5. **Steam 云存档 / 更新覆盖**
   - 语言设置写在 settings 存档里（`SettingsData.textLanguage` 是 `SystemLanguageDetailed` 的 int），
     选过一次就会持久化；Steam Cloud 会同步 settings 存档 → 换机仍保持中文。
   - Steam「验证文件完整性」/游戏更新会**覆盖 `GameAssembly.dll`、`.assets`、`level3`** → 安装器必须备份并可一键恢复；
     若采用 DLL 补丁方案（§8 方案 A2），更新后补丁会失效，必须能检测并重打。
6. **`resources.assets` 与 `.resS`**
   - `resources.assets` 有 `resources.assets.resS`（2.4 MB）。
   - 本次要改的 `Localization` / `Achievements` / 对话 TextAsset 的 `m_Script` 是**内联字节**（不进 `.resS`），
     所以只改 `resources.assets` 即可；`.resS` 保持原样（不要删、不要重打包成不同内容）。
   - 字体补丁不同：会动 `sharedassets0.assets.resS`。
7. **额外**：`StreamingAssets` 里混进了 `ELIAS_Themes/**`（作曲工程原始文件），与本地化无关，别误打包。
8. **`TMP_Settings` 的 `m_fallbackFontAssets` 是全局兜底**：加字体后要确认 `TMP_Settings` 仍是 `resources.assets` 的 pathID 1284，
   且 fallback 顺序（先拉丁后中文或反之）符合预期；Dynamic 字体首次遇到新字会扩图集，注意图集尺寸上限。

---

## 8. 打包器必须做的修改清单

> 核心矛盾：**对话脚本要求语言代码恰好 4 字符**，而 `zhHans` 是 6 字符。
> 两条可行路线，二选一。推荐 **方案 B**（纯资源修改，不动 DLL）。

### 方案 B（推荐）：把“中文”放进 4 字符代码槽 `zhTW`（枚举 16）

> 代价：内部枚举名是 Taiwanese，显示名由我们自己的 `LANG_ZH` 决定（用户看不到）。不变 `GameAssembly.dll`。

必须做：

1. **CSV（`resources.assets` 的 `Localization` TextAsset）**
   - 在表头追加一列 **`zhTW`**（不是 `zhHans`；顺序随意，建议放最后或 KEY 后）。
   - 所有行的 `zhTW` 单元格填简体中文；留空的会显示 key 名。
   - 追加一行 `LANG_ZH`（KEY 列 = `LANG_ZH`），`zhTW` 列填「简体中文」（其它语言列可留空/复制中文）。
   - **UTF-8 无 BOM，首格 `KEY`，CRLF。**
   - `Achievements` 同理加 `zhTW` 列。
2. **对话文本（`resources.assets` 里的 TextAsset）**
   - 把 10 个 `<SCENE>_plPL` 重命名为 **`<SCENE>_zhTW`**（`m_Name`），`m_Script` 写中文 Yarn
     （保留行首 `§`、KEY、`@`、CRLF；正文禁 `§`；KEY 不要改，仍是 `..._EN`）。
   - 同时改 `globalgamemanagers` 的 `ResourceManager.m_Container` key：
     `dialogscripts/<scene>_plpl` → **`dialogscripts/<scene>_zhtw`**（全小写）。
   - **必须**同时改 `DialogSettings.scriptPaths`（`sharedassets0.assets`, pathID 7904）里的 10 条
     `DialogScripts/<SCENE>_plPL` → `DialogScripts/<SCENE>_zhTW`；
     否则这 10 个资源永远不会被 `Resources.LoadAsync` 加载。
     （若不想动 sharedassets0，可改为**追加** 10 条新路径 + 新增 10 个 TextAsset，但要多写 10 个对象和 10 个 key。）
3. **`level3`**
   - `LanguagePage.languageKeys`：两种做法
     - 追加 `{16, "LANG_ZH"}`（14 项，已验证可保存/重读）——最简单；
     - 或把被复用的那一项的 key 就地替换（例：复用 `daDK` 时把 `{23,"LANG_DK"}` 改成 `{16,"LANG_ZH"}`，仍 13 项）。
     仅影响页头 Written/Spoken 的显示名；不改也不会崩，只是会显示英文枚举名 `Taiwanese`。
   - 文本语言页 `TextPage_Pf`：把**某个现有项**的 `language` 改为 **16**（推荐牺牲一个无语音的小语种，如 `daDK`/`fiFI`/`noNO`/`svSE`；
     不要选 enUS/frFR/itIT/deDE/esES，那些有语音）。
   - 该项的**显示文本**是 TMP_Text 的 `m_text`（UTF-8 长度前缀，直接烘在 level3 里，不是 LocalizeText），
     需要修改。TMP_Text 没有可生成的 typetree（`TypeTreeGeneratorAPI` 对 `Unity.TextMeshPro.dll` 全部失败），
     可行的做法：
     - **等字节长度原地替换**（推荐，零结构改动）：把该 label 对象原始字节里的
       `<4字节长度><UTF-8 文本><补齐>` 整体替换为**UTF-8 字节数完全相同**的新串，
       例如 `Português`(11B) → `中文版`(9B)+2 空格；`Dansk`(5B) → `中文`(6B) 不行，需 `中 文`(7B) 之类。
       只要总字节数与 4 字节对齐后的 padding 不变，对象大小不变，SerializedFile 无需重排。
     - 或生成/手写 TMP_Text typetree 后用 `save_typetree`（工作量大，需校验）。
   - 第 5 点（语音页 `AudioLanguagePage_Pf`）**不需要**动。
4. **字体（`sharedassets0.assets` + `resources.assets`）**
   - 生成/引入含简体中文的 `TMP_FontAsset`（Dynamic 或预烘焙子集），加入 `TMP_Settings.m_fallbackFontAssets`。
   - 若必须改 `sharedassets0.assets`，同时产出匹配的 `sharedassets0.assets.resS` 并一起安装。
5. **平台设置（可选保险）**
   - `SteamPlatformSettings`（pathID 7927，脚本 pathID 756）的 `supportedLanguages` 追加 `16`。
6. **打包一致性校验（建议写进 build 脚本）**
   - `Localization` 表头含 `zhTW`；`dictionary["KEY"]` 含 `zhTW`。
   - 10 个 `*_zhTW` TextAsset 存在，`m_Name` 精确等于 `<SCENE>_zhTW`（大小写敏感）。
   - `ResourceManager.m_Container` 有 10 个 `dialogscripts/<scene>_zhtw`。
   - `DialogSettings.scriptPaths` 有 10 个 `DialogScripts/<SCENE>_zhTW`。
   - `level3` 的 `languageKeys` 含 `(16,"LANG_ZH")`（14 项，或替换法下仍 13 项）；`TextPage_Pf` 有且仅有一个 `language==16` 的项。
   - `TMP_Settings.m_fallbackFontAssets` 含中文字体。

### 方案 A（不推荐，需改 `GameAssembly.dll`）：保留 `zhHans`

- A1：改 `Game.ParseDialogScriptLangCode`（RVA `0x391670`）的常量：`len-4/4` → `len-6/6`。
  **会破坏所有 4 字符语言**，除非改成“找最后一个 `_` 之后的部分”（需要代码洞/重写指令，风险高）。
- A2：改 `global-metadata.dat` 里字符串字面量 `"zhHans"` → 一个 4 字符代码（如 `zhCN`），
  令 `GetLanguageCode(13)` 返回 4 字符；CSV 列名、对话后缀、都跟着用 `zhCN`。
  这样**保留枚举 13**（`languageKeys {13,...}`、UI 项 `language=13`），但需要重写 metadata 的字符串字面量块（长度变化 → 需重排/改 size 字段），
  且游戏更新会覆盖，必须可检测重打。
- 两条都要在安装器里备份 `GameAssembly.dll` / `global-metadata.dat` 并支持恢复。

### 数据/命名约定（两种方案通用）

- **`data/zhHans/**` 的目录名可以保留**（只是工程内部命名），但**导出到游戏时**列名/后缀必须按方案改成 `zhTW`（或 `zhCN`）。
  → 建议 `DATA_SCHEMA.md` 增加一句：`zhHans` 是工程内部代号，游戏内实际 locale 代码由打包器按 4 字符约束映射。

---

## 9. 对现有文档的更正（重要）

| 文档 | 原文 | 实际（已确认） |
|---|---|---|
| `TECH_NOTES.md` §3.3 / `DATA_SCHEMA` | Yarn 行以 `\x00\x00` 开头 | **以 `§`（U+00A7，UTF-8 `C2 A7`）开头**；`§` 是解析器的记录分隔符，正文中出现会截断 |
| `TECH_NOTES.md` §3.3 | 把 `*_plPL` 改名 `*_zhHans` 即可（“已实测可行”） | 只验证了“能保存/能重读”，**运行时会被解析成 `"Hans"`，对话全空**。必须 4 字符后缀 |
| `TECH_NOTES.md` §7 | “`SteamPlatformSettings` 字段 `supportedLanguages`” | `SteamPlatformSettings` **类**没有该字段；是**名为 `SteamPlatformSettings` 的 `GamePlatformSettings` 资产**（pathID 7927） |
| `TECH_NOTES.md` §3.3 | 场景列表含 `TEST`, `TESTYARN` | 正确；但 `DialogSettings.scriptPaths` 里还有 `CANDLEHILL/FLOWERING/...` 共 10 个 × 18 语言 = 180 条，改名要同步 |
| `TECH_NOTES.md` §2 | `LanguagePage` 的 `languageKeys` 只用于显示名 | 正确；但需补充：**语言项本身也是静态 13 项**，`languageKeys` 与菜单项是两套东西（13 vs 13 恰好数量相同，容易误判） |
| `TECH_NOTES.md` §3.1 | Localization 约 1770 行 | 实测 `data/source/localization.csv` 为 **890 行**（含表头），18 个语言列，无双字节 BOM |

---

## 10. 必须实测的 5 个点（按优先级）

1. **对话链路（最关键）**：按方案 B 改名后，进游戏触发一段对话，确认
   - 字幕是中文（而不是空白/英文/key 名）；
   - `DialogScript` 的 key 确实是 `zhTW`（可在 `LocalizationManager` 之外用日志确认，或直接看字幕）。
   → 若空白，检查 `m_Name` 是否精确 `_zhTW`、`scriptPaths` 是否改、`m_Container` key 是否 `_zhtw`。
2. **缺音频不卡流程**：把语音语言留在 enUS、文本选中文，确认对话能正常推进（无 clip 时用 `noAudioDisplayTime`/默认时长），
   且 Addressables 对不存在的 `DialogScripts/<SCENE>_zhTW` label **不抛异常**（只 warning）。
3. **UI 选择与持久化**：语言页能选到「简体中文」（第 14 项/被复用项），页头 Written 显示「简体中文」，
   重启游戏后仍是中文（settings 存档持久化），Steam 云同步后仍生效。
4. **字体覆盖**：全 UI 扫描（主菜单、设置、对话框、任务、成就、加载提示）确认**没有豆腐块/空字**；
   重点看标点（，。！？「」…）和常用 3500 字。若用 Dynamic fallback，确认首次显示不卡顿、图集不溢出。
5. **空值/缺列兜底**：故意留空若干 `zhTW` 单元格，确认显示 key 名而不是崩溃；确认 CSV 无 BOM 时 `LoadCSV` 成功
   （若首格变 `\uFEFFKEY`，整包文本会全变 key 名 —— 这是最容易“看起来打包成功但游戏全英文 key”的故障）。

---

## 附录 A：关键 RVA 速查

| 符号 | RVA |
|---|---|
| `SystemLanguageExt.GetLanguageCode` | `0x1A7D9F0`（跳转表 `0x1A7DBDC`，27 项） |
| `SystemLanguageExt.GetLanguageCodeStadia` | `0x1A7DC50`（表 `0x1A7DE3C`） |
| `PlatformHelper.FromCountryCode` | `0x8D28A0` |
| `LocalizationHelper.LoadCSV` | `0x8D0A30` |
| `LocalizationHelper.AddCSV` | `0x8D0E00` |
| `LocalizationManager..ctor` | `0x8D1280` |
| `LocalizationManager.LoadDictionary` | `0x8D1750`（`Resources.Load("Localization", typeof(TextAsset))`） |
| `LocalizationManager.LoadCSV` | `0x8D1840` |
| `LocalizationManager.GetLanguages` | `0x2F3EF0`（`return this.languages`） |
| `LocalizationManager.get_language` | `0x8D1190`（`return languages[selectedLanguageIndex]`） |
| `LocalizationManager.SelectLanguage` | `0x8D1870` |
| `LocalizationManager.SelectLanguageWithCode` | `0x8D1930`（在 `dictionary["KEY"]` 里找列） |
| `LocalizationManager.Localize(key,int)` | `0x8D1D00`（越界/空 → 返回 key） |
| `ByteReader.ReadCSV` | `0x75B320` |
| `LanguagePage.Open` | `0x3F7AA0` |
| `LanguagePage.UpdateLanguage` | `0x3F7B90` |
| `MenuPage.Next` / `Previous` | `0x409E60` / `0x409F50` |
| `MenuSelection.DoItemAction` | `0x40AB20`（case 22/23 在 `0x40B494` / `0x40B47E`） |
| `Game.LoadDialogScripts` | `0x391290` |
| `Game.ParseDialogScriptLangCode` | `0x391670`（`Substring(len-4,4)`，已内联） |
| `DialogManager.OnLanguageChanged` | `0x805200` |
| `DialogManager.ReloadDialogScripts` | `0x805310` |
| `DialogScript.Read/ReadLine/ReadEntries` | `0x80E250` / `0x80E370` / `0x80E690`（`§` = `0xA7`） |
| `LocalizeText.Localize` | `0x3FF3A0`（不设字体） |
| `LocalizeText.OnLanguageChanged` | `0x4003C0`（`fontAsset.GetFont(...)` → `textComponent.font`） |
| `FontLanguage.GetFont` | `0x38B730` |
| `App.AtSetup` | `0x6A5F20`（平台语言 → `SelectLanguage`） |
| `SettingsManager.SetDirty` / `SaveSettings` | `0x70F7C0` / `0x70F850` |

## 附录 B：关键资源对象

| 对象 | 文件 | pathID |
|---|---|---|
| `Localization` TextAsset | `resources.assets` | （按名称查找） |
| `Achievements` TextAsset | `resources.assets` | （按名称查找） |
| `TMP Settings`（ScriptableObject） | `resources.assets` | **1284** |
| `DialogSettings` | `sharedassets0.assets` | **7904**（`scriptPaths` 180 条） |
| `LanguagePage` | `level3` | **58528**（GO `LanguageSettings_Pf`） |
| `TextPage_Pf` | `level3` | **59133**（13 个 `MenuSelection`，`_itemAction=22`） |
| `AudioLanguagePage_Pf` | `level3` | **59084**（5 个，`_itemAction=23`） |
| `SteamPlatformSettings`（`GamePlatformSettings`） | `sharedassets0.assets` | **7927**，`supportedLanguages=[1,7]` |
| ResourceManager 容器 | `globalgamemanagers` | 330 条，key 全小写 |
