# Wavetale 简体中文汉化 Mod — 技术笔记

> **最终实现修正（以此为准）**
>
> 1. 对话脚本名解析只取文件名**最后 4 个字符**（`Substring(len-4,4)`），
>    因此 `zhHans`（6 字符）不能用于对话。最终内部槽位使用
>    **`zhTW`（SystemLanguageDetailed.Taiwanese = 16，4 字符）**；UI 仍显示“简体中文”。
> 2. 语言页的 13 个选项是场景里的静态 `MenuSelection`，不是 CSV 表头。
>    最终**克隆一个现有项**，新增第 14 个菜单项“中文（简体）”，
>    `MenuPage.menuItems` 从 13 项变为 14 项；原有 13 种语言（含丹麦语）保持不变。
>    实现见 `tools/language_menu_clone.py`。
> 3. Yarn 行首实际是 **`§`（U+00A7，UTF-8 `C2 A7`）**，不是 `\x00\x00`。
> 4. 对话路径列表 `DialogSettings.scriptPaths`（sharedassets0 pathID 7904，180 条）
>    必须把 10 个 `*_plPL` 改成 `*_zhTW`，否则不会加载中文对话资源。
> 5. 中文字体使用新增的 Noto Sans SC 动态 TMP_FontAsset，并加入全部 22 个字体
>    的 fallback 与 `TMP_Settings` 全局 fallback。
>
> 下面第 2/3 节保留最初分析时的 `zhHans` 记述，具体实现以本节和
> `docs/LOCALIZATION_FLOW.md` 为准。

> 这些结论来自对正版 Steam 客户端（AppID 1823930，Unity 2019.4.40f1 / IL2CPP）的实际分析。
> 除非特别说明，游戏根目录为：
> `D:\Program Files (x86)\Steam\steamapps\common\Wavetale`

## 1. 游戏结构关键文件

```
Wavetale/
  GameAssembly.dll
  Wavetale_Data/
    globalgamemanagers                 # ResourceManager（Resources.Load 索引）在这里
    resources.assets                   # Localization/Achievements/各场景 Yarn TextAsset 在这里
    level3                             # 主菜单场景，LanguagePage 在这里
    sharedassets0.assets               # TMP_FontAsset / 字体资源 / 大量 UI 预制体
    StreamingAssets/aa/...             # Addressables：只有 localizeddialog 音频 bundle
```

Addressables 的 `localizeddialog_assets_all_*.bundle` 只有 **5680 个语音 AudioClip**（EN/DE/ES/FR/IT），
没有文本。文本和 UI 字符串都在内建 Resources 里。

## 2. 本地化系统

`Assembly-CSharp.dll`（IL2CPP）中的关键类：

- `ZP.LocalizationManager`
  - `string[] languageCodes`（CSV 表头）
  - `SystemLanguageDetailed[] languages`
  - `Dictionary<string, string[]> dictionary`
  - `GetLanguages()` 返回 CSV 表头解析出的语言
  - `LoadDictionary()` / `LoadCSV(TextAsset)` 从 `Resources.Load<TextAsset>("Localization")` 读取
  - `SelectLanguageWithCode(string)` 用 CSV 里的语言代码选择列
  - 日志字符串：`LOCALIZATION: Failed to initialize with language "{0}", defaulting to enUS`
- `ZP.LocalizationHelper.LoadCSV(...)` 解析 CSV 表头 -> `languageCodes` + `SystemLanguageDetailed[]`
- `SystemLanguageExt.GetLanguageCode(SystemLanguageDetailed)` 返回语言代码。
  - 字符串字面量里同时存在 `enUS`、`esES`、`zhHans`，所以简体中文代码是 **`zhHans`**。
- `SystemLanguageDetailed` 枚举已经内置：
  - `Chinese_Simplified = 13`
  - `Chinese_Traditional = 14`
- `LanguagePage`（主菜单语言页）：
  - `languageKeys: LanguageKey[]`，元素为 `{ int language; string localizationKey; }`
  - 现有 13 项：EN(1), DE(7), DK(23), ES(5), FI(24), FR(3), IT(8), JP(9), KR(12), NO(22), PT(10), RU(15), SE(21)
  - 只用于“显示名 key”查找；实际可选语言来自 `LocalizationManager.GetLanguages()`（CSV 表头）。
  - 追加 `{13, "LANG_ZH"}` 即可让中文显示为“简体中文”。
  - 该对象在 `level3` 中，pathID = `58528`（不同版本可能变，脚本应按类型/名称查找）。

## 3. 文本数据

### 3.1 UI / 系统字符串：`resources.assets` 里的 TextAsset `Localization`

CSV 格式，表头：

```
KEY,enUS,esES,frFR,deDE,itIT,csCZ,daDK,nlNL,fiFI,huHU,jaJP,koKR,noNO,plPL,ptPT,ruRU,skSK,svSE
```

约 1770 行。现有 18 列。简体中文需要新增 **`zhHans`** 列。
`LANG_*` 行是语言选择页的显示名（`LANG_EN` 等）。需要新增 `LANG_ZH` 行（各列可只填简体中文，或留空）。

### 3.2 成就：`resources.assets` 里的 TextAsset `Achievements`

同样的 CSV 结构，也新增 `zhHans` 列。

### 3.3 对话：`resources.assets` 里的每个场景 Yarn TextAsset

命名：`<SCENE>_<code>`，例如 `DANDELION_enUS`、`PLAZA_jaJP`。
场景：`CANDLEHILL`, `DANDELION`, `FLOWERING`, `MISC`, `NEEDLEPRICK`, `NIGHTORCHARD`, `PLAZA`, `SLEEPY`, `TEST`, `TESTYARN`。

内容格式（行以 `\x00\x00` 开头）：

```
\x00\x00DANDELION_BainePun_010_EN@Not too bad, eh?\r\n
\x00\x00DANDELION_BainePun_1_010_EN@What did one ocean say to another? Nothing, it just waved!\r\n
```

行格式：`\x00\x00` + `KEY` + `@` + `文本` + `\r\n`。
翻译时只翻译 `@` 后面的文本，保留 `\x00\x00`、KEY、`@`、换行、Yarn 标记（`{...}`、`<...>`、`[[...]]` 等）。

**重要**：`resources.assets` 中存在 `*_plPL` 等未在 UI 中可选的语言（plPL/csCZ/huHU/nlNL/skSK），
其中 plPL 是完整可用的桩数据但不是可选语言。为了不新增对象，可以把 10 个 `*_plPL` TextAsset **重命名/改写为 `*_zhHans`**：
- `m_Name` 改成 `<SCENE>_zhHans`
- `m_Script` 改成中文 Yarn 文本
- 同时修改 `globalgamemanagers` 中 `ResourceManager.m_Container` 的 key：
  `dialogscripts/<scene>_plpl` -> `dialogscripts/<scene>_zhhans`
- PPtr 不用变

已实测可行（UnityPy 1.25.3 + Python 3.14）。

## 4. ResourceManager（Resources.Load 索引）

`globalgamemanagers` 中有一个类型为 `ResourceManager` 的对象。
`obj.read()` 得到 `m_Container: list[tuple[str, PPtr]]`，其中包含：
- `localization`
- `achievements`
- `dialogscripts/<scene>_<code>`

修改 key 后 `d.save()` + `env.save(pack='none', out_path=...)` 即可。

注意：`globalgamemanagers` 是**无扩展名**的 SerializedFile，`env.save` 会写出同名文件。

## 5. UnityPy 读取 MonoBehaviour 的正确方法（关键）

IL2CPP 的 MonoBehaviour 没有序列化 TypeTree，`obj.read()` 会失败。可用 Il2CppDumper 生成的 `DummyDll` + `TypeTreeGeneratorAPI` 生成 typetree。

已安装：
- `UnityPy==1.25.3`
- `TypeTreeGeneratorAPI==0.0.10`

DummyDll 已复制到 `.research/DummyDll/`，`dump.cs` / `scripts.json` / `stringliteral.json` 也在 `.research/`。

工作代码（已实测）：

```python
import glob
from UnityPy.helpers.TypeTreeGenerator import TypeTreeGenerator
from UnityPy.helpers.TypeTreeNode import TypeTreeNode

gen = TypeTreeGenerator("2019.4.40f1")  # 用 2021.3.45f1 也能工作
for p in glob.glob(r"D:\Workspace\Wavetale_chs\.research\DummyDll\*.dll"):
    gen.load_dll(open(p, "rb").read())

def make_tree(asm: str, cls: str):
    ds = []
    for n in gen.get_nodes(asm, cls):
        flag = getattr(n, "m_MetaFlag", 0) or 0
        if n.m_Type in ("UInt8", "SInt8", "bool"):
            flag |= 0x4000  # 关键：bool/byte 后需要 4 字节对齐
        ds.append({
            "m_Level": n.m_Level, "m_Type": n.m_Type, "m_Name": n.m_Name,
            "m_ByteSize": 0, "m_Version": 0, "m_Children": [], "m_MetaFlag": flag,
        })
    return TypeTreeNode.from_list(ds)

tree = make_tree("Assembly-CSharp.dll", "LanguagePage")
obj.read_typetree(tree)
obj.save_typetree(data, tree)
```

保存 `.assets`：

```python
env.save(pack="none", out_path=r"D:\Workspace\Wavetale_chs\dist\gamefiles")
```

## 6. 字体 / 中文渲染

- `sharedassets0.assets` 中有 22 个 `TMP_FontAsset`（script pathID 1426），包括：
  - `LiberationSans SDF` (8153, Static, 默认字体)
  - `LiberationSans SDF - Fallback` (8152, Dynamic, source font pathID 0xcef)
  - `NotoSansKR-Regular SDF` (11619, Static)
  - `NotoSansJP-Regular SDF` (11621, Static)
  - `HachiMaruPop-Regular SDF` (11620, Static)
  - 以及 BonteDivine/Caroni/ChelseaMarket 等拉丁字体
- `resources.assets` 中 `TMP Settings`（pathID 1284）的 `m_fallbackFontAssets` 目前只有 `LiberationSans SDF - Fallback`。
- NotoSansJP 是日文字体，**不保证覆盖简体中文常用字**（如 说/门/车/见 等简体字可能没有）。
- 需要字体子任务验证覆盖率，并给出中文渲染方案（候选：把 NotoSansJP/KR 改成 Dynamic + 用内置或新增 Font 资产提供中文 TTF；或替换现有 CJK 字体图集；或增加 TMP 全局 fallback）。
- 游戏已有 `FontLanguage` 类型（`FontLanguage.GetFont(SystemLanguageDetailed)`），但在资源中没有找到 FontLanguage 实例；
  `LocalizeText.fontAsset` 在检查到的对象里都是 null。说明字体选择可能在别处或按语言预制体处理。
  需要进一步分析 `LocalizeText` / `TMP_Text` 的字体来源。

## 7. 平台语言限制

`sharedassets0.assets` 中有 `GamePlatformSettings` 对象（script pathID 756），其中 `SteamPlatformSettings`（pathID 7927）字段 `supportedLanguages` 当前为 `[English_US(1), German(7)]`。
需要验证它是否真的限制可选语言；如果是，追加 `Chinese_Simplified(13)` 或全部语言。其他平台对象也类似。

## 8. 已实测的操作

- 给 `Localization` TextAsset 加列 -> 保存 -> 重新读取，成功。
- `LanguagePage.languageKeys` 追加 `{13, "LANG_ZH"}` -> 保存 -> 重新读取，成功（14 项）。
- 把 `DANDELION_plPL` 重命名为 `DANDELION_zhHans` 并写中文 -> 保存 -> 重新读取，成功。
- 修改 `ResourceManager.m_Container` 的 key -> 保存 -> 重新读取，成功。

## 9. 参考工具

- Il2CppDumper 输出：`.research/dump.cs`（20MB，类/字段/方法签名）
- `.research/scripts.json`：MonoScript pathID -> (name, class, namespace)
- `.research/stringliteral.json`：字符串字面量
- Il2CppDumper 可执行文件：`C:\Users\qq150\AppData\Local\Temp\opencode\wt\il2cpp\dumper6\Il2CppDumper.exe`
- 已经提取的原始文本样本：`C:\Users\qq150\AppData\Local\Temp\opencode\wt\Localization.txt`
