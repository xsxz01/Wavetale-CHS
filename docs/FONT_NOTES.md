# Wavetale 中文字体 / TMP 渲染笔记

> 负责人：字体子任务。产出：`tools/font_patch.py`、`dist/gamefiles/sharedassets0.assets`、
> `dist/font_report.json`、`docs/FONT_NOTES.md`、`tools/assets/fonts/`。
> 游戏：Unity 2019.4.40f1 + IL2CPP + TextMeshPro 2.1.x（TMP 序列化字段见 `.research/dump.cs`）。

## 1. 结论（采用方案 A）

**新增一个 Dynamic `TMP_FontAsset`（Noto Sans SC），把字体数据内嵌进 `sharedassets0.assets`，
并把它挂到所有现有 `TMP_FontAsset` 的 fallback 链上。**

| 项目 | 结果 |
|---|---|
| 字体 | Noto Sans SC Regular（OFL 1.1，`tools/assets/fonts/NotoSansSC-Regular.otf`，8,331,336 B） |
| 新对象 | Texture2D `8700001` / Material `8700002` / Font `8700003` / TMP_FontAsset `8700004` |
| 图集 | 1024×1024 Alpha8，可读、内嵌 1 MiB 空数据（不新增 `.resS`） |
| 采样 | pointSize 32、padding 5、`GlyphRenderMode.SDFAA (4165)`、multi-atlas 开启 |
| 输出 | `dist/gamefiles/sharedassets0.assets`，71,268,800 B（原 61,885,496 B），sha256 `1e9eb893…054656` |
| 覆盖率 | 中文文本 46.6% → **100%**；GB2312 一级字 20.1% → **100%** |
| 原文件 | `dist/gamefiles/sharedassets0.assets` 之外的对象**逐字节未变**（脚本自检） |

## 2. 分析：字体是怎么被选中的

### 2.1 现有字体资产（sharedassets0.assets，22 个 TMP_FontAsset）

| pathID | 名称 | mode | 字符数 | 图集 | 备注 |
|---|---|---|---|---|---|
| 8153 | LiberationSans SDF | Static | 250 | 1024 | `TMP_Settings.m_defaultFontAsset` |
| 8152 | LiberationSans SDF - Fallback | Dynamic | 13 | 512 | 全局默认 fallback，源字体 Font 3311 |
| 11621 | NotoSansJP-Regular SDF | Static | 1346 | 1024 | 日文，pointSize 17，padding 5 |
| 11619 | NotoSansKR-Regular SDF | Static | 958 | 1024 | 韩文（实际是 Hangul + 拉丁，无汉字） |
| 11620 | HachiMaruPop-Regular SDF | Static | 1345 | 1024 | 日式手写 |
| 11618 | GamjaFlower-Regular SDF | Static | 958 | 1024 | 韩式手写 |
| 11602–11617 | Bellerose / Biko / BonteDivine / Caroni / ChelseaMarket / Balsamiq / Fira | 混 | 49–94 | 512/1024 | 拉丁显示字体 |

`LiberationSans SDF` 的 fallback 表 = `[8152]`；`8152` 的 fallback 表 = `[11617, 11621, 11619]`；
BonteDivine/Caroni 组 = `[11616, 11618, 11620]`。**TMP 2.1 的 fallback 搜索是递归的**
（`TMP_FontAssetUtilities.GetCharacterFromFontAsset` → `GetCharacterFromFontAssetsInternal`），
所以只要链上任意一层包含中文字体即可。

### 2.2 TMP_Settings / LocalizeText

- `resources.assets` 的 `TMP Settings`（pathID 1284）：
  - `m_defaultFontAsset` = `(fileID=2, pathID=8153)` → sharedassets0.assets
  - **`m_fallbackFontAssets` 实际为空列表**（不是笔记早期写的“只有 8152”）；
  - `m_defaultFontSize` = 36，`m_defaultFontAssetPath` = `Fonts & Materials/`。
- `LocalizeText.fontAsset` 在 level3/sharedassets0 检查到的对象里全部是 `(0,0)`（null），
  文本实际使用所在 `TextMeshProUGUI` 的 `m_fontAsset`。
- `FontLanguage`（`GetFont(SystemLanguageDetailed)`）在资源里没有实例，未参与运行时字体选择。

因此中文要显示，只有两条路：**改某个会被中文文本使用的字体资产**，或者**进 fallback 链**。

### 2.3 覆盖率（评测方法）

- 用 `.build/font_test/tmp_tree.py` 手写的最小 TypeTree 解析 `TMP_CharacterTable`
  （字段：`m_ElementType, m_Unicode, m_GlyphIndex, m_Scale`，每项 16 B）。
- 样本：`data/zhHans/{localization,achievements}.csv` + `data/zhHans/dialog/*.yarn`，
  共 577 个不重复汉字；另用 GB2312 一级字库（3755 字）。
- 结果：

| 字体集合 | 中文文本 | GB2312 一级 |
|---|---|---|
| NotoSansKR | 0.0% | 0.0% |
| NotoSansJP | 46.3% | 20.1% |
| HachiMaruPop | 46.3% | 20.1% |
| JP ∪ KR ∪ Hachi | **46.6%** | **20.1%** |
| **Noto Sans SC（新）** | **100%** | **100%** |

**必须引入含简体中文的字体**，仅改 fallback 顺序或复用现有 CJK 静态图集不可行。

## 3. 实现细节（`tools/font_patch.py`）

### 3.1 为什么新建字体资产，而不是把 11621 改成 Dynamic

原任务建议把 NotoSansJP(11621) 改 Dynamic，实测评估后放弃，原因：

1. 11621 图集 **已经基本写满**：1346 个字形，空闲矩形只剩 1–3 px 的碎片；
   中文再需要 ~600 字形，必须依赖运行时新建 atlas（TMP 2.1 的 `TryAddGlyphsToNewAtlasTexture` 可用，
   但会增加一次 1 MiB 运行时纹理分配并且 17 px 采样放大到 30+ px 会发虚）。
2. 11621 的 `m_FaceInfo.pointSize = 17`，字形按 17 px 烘焙；中文字号更大，放大后 SDF 边缘质量差。
3. 如果改 `pointSize`，已烘焙的 1346 个日文字形会按新比例缩放（TMP 用
   `fontSize / faceInfo.pointSize`），日文会明显变大/错位，违反“日文不退化”。
4. 新建资产可以独立设置 32 px 采样、全新可读图集、独立材质，**完全不动日/韩字体**。

### 3.2 新增对象

1. **Texture2D 8700001**：克隆 577（LiberationSans Fallback 的可读 Alpha8 图集）的 TypeTree；
   `1024×1024`、`Alpha8`、`m_IsReadable=1`、`image data` = 1 MiB 0、`m_StreamData` 为空。
   内嵌数据保证运行时 TMP 能 `SetPixels/Apply` 写入字形，且不需要额外的 `.resS`。
2. **Material 8700002**：克隆 NotoSansJP 的材质（pathID 97）：
   shader `(fileID=1, pathID=118)`，`_GradientScale=6`、`_ScaleRatioA/B/C=1`、
   `_TextureWidth/Height=1024`，只把 `_MainTex` 指到新图集并改名。
3. **Font 8700003**：克隆 Font 3311（LiberationSans，`m_FontData` 内嵌 TTF）的 TypeTree，
   把 `m_FontData` 换成 8.3 MB 的 Noto Sans SC OTF（`OTTO` magic，sha256 见报告），
   设置 `m_Name/m_FontNames=[Noto Sans SC]`、`m_LineSpacing/m_Ascent/m_Descent`（由 hhea 计算），
   `m_Texture/m_DefaultMaterial` 置空（TMP 只用字体数据，不用旧 Font 纹理）。
4. **TMP_FontAsset 8700004**：克隆 8152 的 Dynamic 配置，字段：
   - `m_AtlasPopulationMode = 1`（Dynamic），`m_IsMultiAtlasTexturesEnabled = 1`
   - `m_SourceFontFile → Font 8700003`，`m_SourceFontFileGUID = md5(otf)`
   - `m_FaceInfo`：Noto Sans SC / Regular / pointSize 32 / upem 1000 / ascent 1160 / descent -288
   - `m_GlyphTable`、`m_CharacterTable` 为空（全部运行时按需生成）
   - `m_AtlasTextures = [8700001]`、`atlas → 8700001`、1024×1024、padding 5、renderMode 4165
   - `m_FreeGlyphRects = [{0,0,1023,1023}]`、`m_UsedGlyphRects = []`
     （对应 TMP `ClearFontAssetTables()` 的初始化逻辑，packingModifier=1）
   - `material → 8700002`、`m_FallbackFontAssetTable = []`（它本身是链尾，避免循环）

### 3.3 fallback 注入策略

对 22 个现有字体（除新字体）逐个写入 `m_FallbackFontAssetTable`：

- 找到列表中**第一个 CJK 备用字体**（11618/11619/11620/11621）的位置，把 8700004 插到它前面；
  没有 CJK 备用字体就追加到末尾。
- 效果：
  - `8152: [11617, SC, 11621, 11619]`、`8153: [8152, SC]`
  - Caroni/BonteDivine 组：`[11616, SC, 11618, 11620]`
  - 拉丁字体仍然优先用自己的字形；中文汉字优先用 Noto Sans SC，避免日文字形变体；
    日文/韩文的假名/Hangul 在这些字体里没有，仍会继续落到 11621/11619（行为不变）。

### 3.4 `resources.assets` 的 TMP_Settings（由主构建调用）

`sharedassets0.assets` 的 fallback 链已能覆盖所有 TMP 文本；全局兜底列表目前为空。
为此脚本提供：

```python
from tools.font_patch import patch_tmp_settings
patch_tmp_settings(r"dist/gamefiles/resources.assets")
```

- 定位 `TMP Settings`（按 `m_Name`），用局部 TypeTree 解析到 `m_fallbackFontAssets` 的偏移，
  在 **原字节流上拼接** 一个新的 `PPtr(m_FileID=默认字体 fileID, m_PathID=8700004)`；
  不重排其它字段，不动 `.resS`。
- 幂等：已包含 8700004 时直接返回 `{"changed": False}`。
- **必须在 `build_mod.py` 生成 `dist/gamefiles/resources.assets` 之后调用**，不要直接改 dist 的原文件。

> 主构建接入示例（`tools/build_mod.py` 调用方）：
> ```python
> import subprocess, sys
> subprocess.check_call([sys.executable, "tools/font_patch.py"])
> from tools.font_patch import patch_tmp_settings
> patch_tmp_settings("dist/gamefiles/resources.assets")
> ```
>
> 顺序必须是：**拷/改平台语言 sharedassets0 → `build_mod.py` 生成 resources.assets →
> `font_patch.py` → `patch_tmp_settings(resources.assets)` → 生成 dist/manifest.json**。
> `font_patch.py` 默认优先把 `dist/gamefiles/sharedassets0.assets` 当输入，因此不会覆盖平台语言补丁；
> 它只新增 4 个对象并修改 22 个字体的 fallback 列表。`sharedassets0.assets` 需要加入 manifest 的文件列表。

## 4. 自测（已执行）

```text
python tools/font_patch.py
  [font] NotoSansSC-Regular.otf  8331336 bytes  upem=1000 asc=1160 desc=-288
  [save] dist/gamefiles/sharedassets0.assets (68.0 MB)
  [report] dist/font_report.json  ok=True
```

脚本 `verify_output()` 与额外检查结果：

- 对象数 12737 → 12741（只新增 8700001–8700004）。
- 除 22 个被写 fallback 的字体外，**所有原对象 raw data 逐字节相同**（包括 11621/11619 字体）。
- 8700004：`m_AtlasPopulationMode=1`、`multi=true`、`source=(0,8700003)`、
  `atlas=(0,8700001)`、`material=(0,8700002)`、fallback 列表为空。
- 8700003：`m_FontData` 8,331,336 B，magic `OTTO`，sha256 与源 OTF 一致。
- 8700001：1024×1024、format 1(Alpha8)、`m_IsReadable=True`、image data 1,048,576 B、
  `m_StreamData` 为空（不需要 `.resS`）。
- 8700002：shader `(1,118)`，`_MainTex → 8700001`，`_TextureWidth/Height=1024`。
- 22 个旧字体全部能直接或间接（8153→8152→SC）到达新字体。
- 全库扫描确认：**所有 22 个 TMP_FontAsset 都只存在于 `sharedassets0.assets`**，其它 level 只持有对它们的
  外部引用；因此“把 22 个字体的 fallback 全部指向 8700004”即可覆盖任何 TMP 文本。
- 文件 externals 与 types 数量未变；新 MonoBehaviour 复用 `script_type_index=122`（TMP_FontAsset）。
- 覆盖率脚本对输出重新统计：`data/zhHans` 577 字 **100%**、GB2312 一级 3755 字 **100%**。
- 输出 sha256 = `1e9eb8936d1c9fc791e8d9161a2fbd64eef13231c394906ab56ab8e517054656`。
- 重复运行（`--src dist/gamefiles/sharedassets0.assets`）：不会重复插入 fallback，对象数仍为 12741。

## 5. 风险 / 限制

1. **运行时图集容量**：1024×1024、32 px 采样约容纳 600–700 个汉字；当前中文字集 577 字基本一图装下，
   超出时依赖 TMP 2.1 的 multi-atlas（已开启）在运行时新建纹理。若后续译文大幅扩张，建议把
   `POINT_SIZE` 降到 24–28 重新生成（脚本顶部常量）。
2. **字形来源**：新字体只覆盖 Noto Sans SC 的 cmap（30,890 字，含 GB2312 全集、CJK 标点、全角符号、
   拉丁/希腊/西里尔）。生僻字/emoji 仍可能缺字，属可接受范围。
3. **未做真机截图验证**：当前环境无法运行游戏，仅做了序列化/结构校验；上线前建议在 Steam 版
   主菜单和一段对话里目视检查（尤其对话字体 Caroni 的中文回退、带描边/阴影的 UI）。
4. **全局 fallback**：`TMP_Settings.m_fallbackFontAssets` 需要主构建调用 `patch_tmp_settings`；
   不调用时仍能显示中文（sharedassets0 内部 fallback 链生效），但少一层兜底。
5. **体积**：`sharedassets0.assets` 61.9 MB → 71.3 MB（+9.4 MB）；不需要额外 `.resS`/字体文件。
6. **平台语言补丁**：如果资产打包子任务之后重新生成 `sharedassets0.assets`，会覆盖本补丁；
   请让 `build_mod.py` 在平台语言修改**之后**再运行 `tools/font_patch.py`（脚本会优先读取
   `dist/gamefiles/sharedassets0.assets` 作为输入，只增不改其它对象）。

## 6. 回滚

- 删除 `dist/gamefiles/sharedassets0.assets`，重新从
  `Wavetale_Data/sharedassets0.assets` 复制原文件即可；本补丁不修改 `.resS`、不修改其它资产文件。
- 安装器只需把 `sharedassets0.assets` 加入备份/还原列表（原文件在 `.chs_backup/`）。

## 7. 许可证

- 字体：**Noto Sans SC**，SIL Open Font License 1.1。
  - 文件：`tools/assets/fonts/NotoSansSC-Regular.otf`
  - 来源：<https://github.com/googlefonts/noto-cjk>（`Sans/SubsetOTF/SC/NotoSansSC-Regular.otf`）
  - 许可证全文：`tools/assets/fonts/LICENSE-OFL.txt`（必须随安装包/仓库分发）
- 该 OTF 被原样内嵌到 `Font.m_FontData`，未做子集化/改名，属于 OFL 允许的再分发形式。

## 8. 复现 / 工具

```bash
# 依赖
pip install UnityPy==1.25.3
pip install fonttools  # 可选：读取度量、统计 cmap 覆盖率

# 重新生成（默认读取游戏原文件，输出到 dist/gamefiles）
python tools/font_patch.py

# 指定输入（例如先由平台语言补丁生成的 sharedassets0.assets）
python tools/font_patch.py --src dist/gamefiles/sharedassets0.assets

# 覆盖率/结构分析脚本（开发用）
python .build/font_test/analyze_coverage.py
python .build/font_test/verify_output.py
```

## 9. 关键实现文件

| 文件 | 作用 |
|---|---|
| `tools/font_patch.py` | 全部补丁逻辑；含 `patch_tmp_settings()` |
| `tools/assets/fonts/NotoSansSC-Regular.otf` | 内嵌字体（OFL） |
| `tools/assets/fonts/LICENSE-OFL.txt` | OFL 许可证 |
| `dist/gamefiles/sharedassets0.assets` | 输出资产 |
| `dist/font_report.json` | 机读报告（覆盖率、pathID、sha256、风险） |
| `.build/font_test/tmp_tree.py` | 手写 TMP_FontAsset TypeTree（22 个资产 byte-identical round-trip 验证） |
| `.build/font_test/analyze_coverage.py` | 字体字符表 vs 中文样本覆盖率 |
| `.build/font_test/verify_output.py` | 输出逐对象校验 |
