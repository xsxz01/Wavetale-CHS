# Wavetale 简体中文汉化 Mod v1.0

为 Steam 正版《Wavetale》补上官方缺失的简体中文语言包。

游戏本身支持 18 种文本语言，但没有简体中文；本 Mod 在不修改 `GameAssembly.dll` 的前提下，补齐 UI、成就、全部对话和中文动态字体，并在语言菜单中**真正新增第 14 个语言项**。新增语言项不影响其他语言，原有语言保持不变。

> 后续版本提示：v1.1 起提供 Mod 管理器；v1.2 起管理器内置汉化 Mod，日常使用不再需要单独运行安装器。

![主菜单](https://raw.githubusercontent.com/xsxz01/Wavetale-CHS/v1.0/docs/assets/main-menu.png)

## 本版内容

- **真正新增语言菜单项**：克隆原语言页的 UI 对象，向 `MenuPage.menuItems` 追加第 14 项，显示为“简体中文”
- **完整文本翻译**：2917 条词条
  - UI / 系统文本：885 条
  - 成就：94 条
  - 对话：1938 条（10 个场景的 Yarn 对话）
- **中文动态字体**：新增 Noto Sans SC Dynamic TMP_FontAsset，并挂到全部 22 个原字体的 fallback 链
  - 当前中文文本覆盖率 100%
  - GB2312 一级字覆盖率 100%
- **对话完整可用**：同步修改 `ResourceManager` 与 `DialogSettings.scriptPaths`，中文对话资源可被游戏正常加载
- **默认语言**：新存档默认文本语言为简体中文；已有存档可在设置中手动切换

![语言页](https://raw.githubusercontent.com/xsxz01/Wavetale-CHS/v1.0/docs/assets/language-page.png)

## 安装

下载并运行：

```
Wavetale_CHS_Setup.exe
```

1. 退出游戏；
2. 运行安装器，自动检测 Steam 库中的 Wavetale，也可手动选择目录；
3. 点击“安装”；
4. 进入游戏：`设置 → 语言 → 文本`，选择“简体中文”。

安装器会：

- 自动备份被覆盖的 4 个资源文件到 `Wavetale_Data\.chs_backup\`
- 逐文件 SHA256 校验
- 失败自动回滚
- 支持“卸载/恢复原版”

## 文件与校验

| 文件 | 大小 | SHA256 |
|---|---:|---|
| `Wavetale_CHS_Setup.exe` | 48,189,057 B (45.96 MB) | `AEFEEAC9EE2375B67617E730E62D7B1C32A0B64824A5DDA570648343D8D103E9` |
| `payload.zip`（可选，手动安装用） | 35,590,844 B (33.94 MB) | `2DC9919EA82709EBAF4FA3D2413760D69A6F9C7F07E184B58862F21229513CE7` |

安装器内嵌的 4 个资源文件哈希记录在 `manifest.json`：

- `resources.assets` — 4,262,776 B
- `globalgamemanagers` — 324,848 B
- `level3` — 6,760,600 B
- `sharedassets0.assets` — 71,268,824 B

## 技术说明

- Unity 2019.4.40f1 / IL2CPP
- 文本在 `resources.assets` 的 TextAsset 中（CSV + Yarn）
- 语言菜单是 `level3` 里的静态 `MenuSelection` 列表；本 Mod 通过克隆 GameObject / RectTransform / CanvasRenderer / MenuSelection / TMP_Text 新增第 14 项
- 游戏对话系统只接受 4 字符语言代码，因此内部槽位使用 `zhTW`（enum 16），界面显示为“简体中文”
- 中文对话 TextAsset 为 `*_zhTW`，并同步更新 `globalgamemanagers` 的 `ResourceManager` 与 `sharedassets0.assets` 的 `DialogSettings.scriptPaths`
- 中文动态字体与 OFL 许可证已随包提供

## 验证

- 游戏内主菜单、设置页中文显示正常
- 语言页已确认原有语言不变，并新增“简体中文”
- 资源打包后重新加载校验通过：CSV 列、Yarn KEY、ResourceManager、LanguagePage、DialogSettings、平台语言
- 安装器：41 项核心逻辑测试 + 27 项 exe 自检通过

## 已知限制

1. 文本以机器翻译为默认，专有名词和语气可能不完美；已对 63 条高频 UI 词条做人工校正。仓库内提供可视化编辑器 `editor/translator_editor.py`，可继续人工微调。
2. 游戏更新或 Steam“验证文件完整性”会覆盖 Mod，需要重新安装。
3. 安装器为 PyInstaller 单文件程序，部分杀毒软件可能误报，可加入白名单。
4. 本 Mod 为资源型安装，不修改游戏可执行代码。

## 字体许可

中文字体使用 **Noto Sans SC**，遵循 SIL Open Font License 1.1。
许可证见仓库 `tools/assets/fonts/LICENSE-OFL.txt`，发布包内提供 `THIRD_PARTY_LICENSES.txt`。

## 反馈

欢迎在 GitHub Issues 反馈翻译、排版或兼容性问题。提交问题时请附上：

- 游戏版本 / Steam AppID（1823930）
- 出问题的界面或对话截图
- `Wavetale_Data\Player.log`（如有）
