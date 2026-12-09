# 文档截图说明

本目录存放 README 与发布说明使用的界面截图。文档中统一使用相对路径 `docs/assets/<文件名>`；发布说明使用对应 tag 的 raw 链接。

## 文件列表

| 文件 | 内容 | 来源 |
|---|---|---|
| `main-menu.png` | 游戏主菜单（中文） | 游戏内截图 |
| `language-page.png` | 语言设置页（文本：中文（简体）） | 游戏内截图 |
| `editor-main.png` | 翻译编辑器默认界面（2,917 条词条） | 本项目生成 |
| `editor-edit.png` | 翻译编辑器搜索 + 人工译文编辑状态 | 本项目生成 |
| `manager-main.png` | Mod 管理器主界面（v1.2 居中面板 + 背景高斯模糊） | Mod 管理器任务生成 |
| `manager-mods.png` | 管理 Mod 页（内置汉化、导入、校验、安装） | Mod 管理器任务生成 |
| `manager-backups.png` | 备份与恢复页 | Mod 管理器任务生成 |
| `manager-settings.png` | 设置与关于页 | Mod 管理器任务生成 |
| `installer-main.png` | 单文件安装器向导主界面（开发 / 备用） | 安装器任务生成 |
| `installer-welcome.png` | 安装器欢迎页 | 安装器任务生成 |
| `installer-confirm.png` | 安装器确认页 | 安装器任务生成 |
| `installer-progress.png` | 安装器进度页 | 安装器任务生成 |
| `installer-done.png` | 安装器完成页 | 安装器任务生成 |
| `installer-maintain.png` | 安装器维护 / 恢复页 | 安装器任务生成 |

README 主要使用 `manager-main.png`、`main-menu.png`、`language-page.png`、`editor-main.png`、`editor-edit.png`，安装器章节使用 `installer-main.png`。v1.2 发布说明还会引用 `manager-main.png`、`installer-main.png` 与编辑器截图。

> `installer-*.png` 与 `manager-*.png` 由安装器 / 管理器任务产出。若构建文档时尚未生成新版图，README 与发布说明中的引用会暂时显示为破图，补图后即可正常显示。

## 管理器截图

管理器截图由 exe 自身离屏渲染：

```powershell
Wavetale_Mod_Manager.exe --screenshot docs\assets
```

会生成 `manager-main.png`、`manager-mods.png`、`manager-backups.png`、`manager-settings.png`。v1.2 起主界面为居中面板，背景使用高斯模糊磨砂效果。

## 编辑器截图生成方法

1. 在仓库根目录启动编辑器（使用真实 `data/translations.json`）：

   ```powershell
   python editor/translator_editor.py
   ```

2. 等待窗口完成布局（默认 1500×960，约 2 秒）。
3. 用 Win32 `PrintWindow`（`PW_RENDERFULLCONTENT`）捕获窗口，避免截入桌面和其他窗口。
   - 截图进程需声明 Per-Monitor DPI 感知（`SetProcessDpiAwarenessContext(-4)`），否则窗口坐标会按 DPI 虚拟化，右侧和底部会被裁掉。
4. 另截一张编辑状态：搜索“退出”→ 选中 `MAINMENU_EXIT` → 在“人工译文”框填入示例译文，然后捕获。

两张截图均为 1522×1046 PNG（含窗口边框），对应 1500×960 客户区。

## 约定

- 截图保持系统默认浅色主题，不添加水印或标注（管理器自身界面除外）。
- 新增截图请同步更新上表，并在 README / 发布说明中使用相对路径或对应版本的 raw 链接。
- 发布说明中的 raw 链接写死版本 tag，例如 `https://raw.githubusercontent.com/xsxz01/Wavetale-CHS/v1.2/docs/assets/manager-main.png`。
