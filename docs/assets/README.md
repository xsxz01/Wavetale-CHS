# 文档截图说明

本目录存放 README 与发布说明使用的界面截图。文档中统一使用相对路径 `docs/assets/<文件名>`；发布说明使用对应 tag 的 raw 链接。

## 文件列表

| 文件 | 内容 | 来源 |
|---|---|---|
| `main-menu.png` | 游戏主菜单（中文） | 游戏内截图 |
| `language-page.png` | 语言设置页（文本：中文（简体）） | 游戏内截图 |
| `editor-main.png` | 翻译编辑器默认界面（2,917 条词条） | 本项目生成 |
| `editor-edit.png` | 翻译编辑器搜索 + 人工译文编辑状态 | 本项目生成 |
| `installer-main.png` | 单文件安装器向导主界面 | 安装器任务生成 |
| `manager-main.png` | Mod 管理器主界面 | Mod 管理器任务生成 |

> `installer-*.png` 与 `manager-*.png` 由安装器 / 管理器任务产出。若构建文档时尚未生成，README 与发布说明中的引用会暂时显示为破图，补图后即可正常显示。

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

- 截图保持系统默认浅色主题，不添加水印或标注。
- 新增截图请同步更新上表，并在 README / 发布说明中使用相对路径或对应版本的 raw 链接。
