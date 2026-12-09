"""Wavetale Mod 管理器 —— Tkinter 窗口层。

界面由 :mod:`mm_render` 渲染成图片，本模块负责：
  * 显示图片、鼠标悬停 / 点击命中的区域
  * 后台线程执行安装 / 卸载 / 校验 / 恢复，进度与日志实时刷新
  * 确认框、错误框、输入框（真实 Tk Entry 叠加在绘制出的输入框上）
"""

from __future__ import annotations

import os
import queue
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import traceback
from pathlib import Path
from tkinter import filedialog

from PIL import ImageTk

import mm_core as core
import mm_render as ui

PAGES = ("main", "mods", "backups", "settings")


def _find_icon() -> Path | None:
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "assets" / "icon.ico")
    here = Path(__file__).resolve().parent
    candidates.extend([
        here.parent / "installer" / "icon.ico",
        here / "icon.ico",
        Path(sys.executable).resolve().parent / "Wavetale_Mod_Manager.ico",
    ])
    for path in candidates:
        try:
            if path.is_file():
                return path
        except OSError:
            continue
    return None


class App:
    def __init__(self, root: tk.Tk, payload_path: Path | None,
                 game_override: str | None = None, initial_page: str = "main",
                 scale: float | None = None):
        self.root = root
        self.payload_path = payload_path
        self.log = core.ManagerLog()
        self.log.write(f"{core.APP_NAME} {core.APP_VERSION} 启动")
        self.config = core.load_config()
        self.scale = float(scale or _compute_scale(root))
        self.game_dir = self._initial_game_dir(game_override)
        self.payload_error = ""

        self.page = initial_page if initial_page in PAGES else "main"
        self.hover: str | None = None
        self.modal: dict | None = None
        self.modal_callbacks: dict[str, object] = {}
        self.entry: tk.Entry | None = None
        self.input_action = None
        self.input_initial = ""

        self.busy = False
        self.progress = 0.0
        self.progress_label = ""
        self.busy_log: list[str] = []
        self.current_task = ""
        self.queue: queue.Queue = queue.Queue()

        self.toast_text = ""
        self.toast_seq = 0
        self.last_render = 0.0
        self.regions: list[ui.Region] = []
        self.photo = None
        self._destroyed = False

        self.keep_backup = bool(self.config.keep_backup)
        self.launch_args = str(self.config.launch_args or "")
        self.mod_page = 0
        self.backup_page = 0

        self.dashboard = None
        self.mods: list = []
        self.backups: list = []
        self.active_key = None

        self._build_window()
        self.refresh_dashboard()
        self.render()
        self.root.after(50, self._poll)

    # -- 初始化 -------------------------------------------------------
    def _initial_game_dir(self, override: str | None) -> str:
        candidates = []
        if override:
            candidates.append(override)
        if self.config.game_dir:
            candidates.append(self.config.game_dir)
        for candidate in candidates:
            ok, _ = core.try_validate_game_dir(candidate)
            if ok:
                return str(candidate)
        detected = core.detect_game_dir()
        if detected is not None:
            self.config.game_dir = str(detected)
            try:
                core.save_config(self.config)
            except OSError:
                pass
            return str(detected)
        return candidates[0] if candidates else ""

    def _build_window(self) -> None:
        self.root.title(f"{core.APP_NAME} {core.APP_VERSION}")
        self.root.configure(bg="#1b0f20")
        self.root.resizable(False, False)
        icon = _find_icon()
        if icon is not None:
            try:
                self.root.iconbitmap(default=str(icon))
            except tk.TclError:
                pass

        self.canvas = tk.Canvas(self.root, width=self._width, height=self._height,
                                highlightthickness=0, bd=0, bg="#1b0f20")
        self.canvas.pack(fill="both", expand=True)
        self.image_item = self.canvas.create_image(0, 0, anchor="nw")

        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Button-1>", self._on_click)
        self.canvas.bind("<Leave>", self._on_leave)
        self.canvas.configure(cursor="arrow")
        self.root.bind("<Escape>", lambda _event: self._on_escape())
        self.root.bind("<Return>", lambda _event: self._on_enter())
        self.root.bind("<F5>", lambda _event: self._manual_refresh())
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # 基准尺寸 1000x680，按 DPI 缩放
        self.root.update_idletasks()
        width, height = self._width, self._height
        x = max(0, (self.root.winfo_screenwidth() - width) // 2)
        y = max(0, (self.root.winfo_screenheight() - height) // 2 - 24)
        self.root.geometry(f"{width}x{height}+{x}+{y}")

    @property
    def _width(self) -> int:
        return int(round(1000 * self.scale))

    @property
    def _height(self) -> int:
        return int(round(680 * self.scale))

    # -- 数据 ---------------------------------------------------------
    def refresh_dashboard(self) -> None:
        try:
            self.dashboard = core.load_dashboard(self.game_dir, self.payload_path)
        except Exception as exc:  # noqa: BLE001 - 界面不能因扫描失败而崩溃
            self.log.write(f"扫描失败：{exc}")
            self.payload_error = str(exc)
            return
        dash = self.dashboard
        if dash.game.path:
            self.game_dir = dash.game.path
        self.mods = dash.mods
        self.backups = dash.backups
        self.active_key = dash.active_key
        self.payload_error = dash.payload_error
        max_mod_page = max(0, (len(self.mods) - 1) // 4)
        self.mod_page = min(self.mod_page, max_mod_page)
        max_backup_page = max(0, (len(self.backups) - 1) // 4)
        self.backup_page = min(self.backup_page, max_backup_page)

    def save_config(self) -> None:
        self.config.game_dir = self.game_dir
        self.config.launch_args = self.launch_args
        self.config.keep_backup = self.keep_backup
        try:
            core.save_config(self.config)
        except OSError as exc:
            self.log.write(f"保存配置失败：{exc}")

    def _view(self) -> ui.View:
        dash = self.dashboard
        game = getattr(dash, "game", None)
        builtin = getattr(dash, "builtin", None)
        return ui.View(
            page=self.page,
            game=game,
            payload_ready=bool(getattr(dash, "payload_ready", False)),
            payload_version=str(getattr(builtin, "version", "") or ""),
            payload_error=self.payload_error,
            mods=self.mods,
            active_key=self.active_key,
            mod_page=self.mod_page,
            backups=self.backups,
            backup_page=self.backup_page,
            hover=self.hover,
            busy=self.busy,
            progress=self.progress,
            progress_label=self.progress_label,
            busy_log=list(self.busy_log)[-4:],
            modal=self.modal,
            status=self.toast_text,
            keep_backup=self.keep_backup,
            launch_args=self.launch_args,
            mods_dir=str(core.managed_mods_dir()),
            log_path=str(self.log.path),
            app_version=core.APP_VERSION,
            scale=self.scale,
        )

    # -- 渲染 ---------------------------------------------------------
    def render(self) -> None:
        if self._destroyed:
            return
        try:
            image, regions = ui.render(self._view())
            self.photo = ImageTk.PhotoImage(image)
            self.canvas.itemconfigure(self.image_item, image=self.photo)
            self.regions = regions
            self._sync_input()
            self.last_render = time.time()
        except Exception:  # noqa: BLE001
            self.log.write("界面渲染失败：\n" + traceback.format_exc())

    def _sync_input(self) -> None:
        if not self.modal or self.modal.get("kind") != "input":
            if self.entry is not None:
                try:
                    self.entry.destroy()
                except tk.TclError:
                    pass
                self.entry = None
            return
        rect = next((region.box for region in self.regions
                     if region.id == "modal_input"), None)
        if rect is None:
            return
        x0, y0, x1, y1 = rect
        pad_x = int(12 * self.scale)
        pad_y = int(6 * self.scale)
        if self.entry is None:
            font = tkfont.Font(family="Microsoft YaHei UI",
                               size=-max(9, int(13 * self.scale)))
            self.entry = tk.Entry(
                self.canvas, font=font, bd=0, relief="flat",
                bg="#181020", fg="#fdf4fb", insertbackground="#f7a9d3",
                selectbackground="#a34d80", selectforeground="#fff7fc",
                highlightthickness=0,
            )
            self.entry.place(x=x0 + pad_x, y=y0 + pad_y,
                             width=max(40, x1 - x0 - pad_x * 2),
                             height=max(20, y1 - y0 - pad_y * 2))
            self.entry.insert(0, self.input_initial)
            self.entry.bind("<Return>", self._entry_return)
            self.entry.bind("<Escape>", self._entry_escape)
            self.root.after(30, self._focus_entry)
        else:
            self.entry.place(x=x0 + pad_x, y=y0 + pad_y,
                             width=max(40, x1 - x0 - pad_x * 2),
                             height=max(20, y1 - y0 - pad_y * 2))

    def _focus_entry(self) -> None:
        if self.entry is not None:
            try:
                self.entry.focus_set()
                self.entry.select_range(0, "end")
                self.entry.icursor("end")
            except tk.TclError:
                pass

    # -- 命中 / 交互 ---------------------------------------------------
    def _hit(self, x: int, y: int) -> ui.Region | None:
        modal_only = bool(self.modal) or self.busy
        for region in reversed(self.regions):
            if modal_only:
                if not (region.id.startswith("modal:") or region.id == "modal_input"):
                    continue
            elif region.id.startswith("modal:"):
                continue
            if region.contains(x, y):
                return region
        return None

    def _on_motion(self, event) -> None:
        region = self._hit(int(event.x), int(event.y))
        hover = region.id if region else None
        cursor = region.cursor if region else "arrow"
        try:
            self.canvas.configure(cursor=cursor)
        except tk.TclError:
            pass
        if hover != self.hover:
            self.hover = hover
            self.render()

    def _on_leave(self, _event) -> None:
        if self.hover is not None:
            self.hover = None
            try:
                self.canvas.configure(cursor="arrow")
            except tk.TclError:
                pass
            self.render()

    def _on_click(self, event) -> None:
        if self.busy:
            return
        region = self._hit(int(event.x), int(event.y))
        if region is None:
            return
        self._dispatch(region.id)

    def _dispatch(self, action: str) -> None:
        if action.startswith("modal:"):
            self._modal_button(action)
            return
        if action == "modal_input":
            self._focus_entry()
            return
        if self.modal:
            return

        if action == "back":
            self.go("main")
        elif action == "nav:mods":
            self.go("mods")
        elif action == "nav:backups":
            self.go("backups")
        elif action == "nav:settings":
            self.go("settings")
        elif action == "action:quit":
            self._on_close()
        elif action == "action:launch":
            self.launch_game()
        elif action == "action:open_game":
            self.open_game()
        elif action == "action:open_game_path":
            self.open_game()
        elif action == "home:detect":
            self.detect_game()
        elif action == "home:browse":
            self.browse_game()
        elif action == "action:open_mods":
            self.open_mods()
        elif action == "action:import":
            self.import_mod()
        elif action == "action:open_backups":
            self.open_backups()
        elif action.startswith("pager:mods:"):
            self._pager("mods", action.rsplit(":", 1)[1])
        elif action.startswith("pager:backups:"):
            self._pager("backups", action.rsplit(":", 1)[1])
        elif action == "mods:format":
            self.show_format_help()
        elif action in ("mods:dev_guide", "link:dev_guide"):
            self.open_dev_guide()
        elif action.startswith("mod:row:"):
            self.show_mod_details(action[len("mod:row:"):])
        elif action.startswith("mod:install:"):
            self.ask_install(action[len("mod:install:"):])
        elif action.startswith("mod:uninstall:"):
            self.ask_uninstall()
        elif action.startswith("mod:verify:"):
            self.ask_verify(action[len("mod:verify:"):])
        elif action.startswith("backup:row:"):
            self.show_backup_details(action[len("backup:row:"):])
        elif action.startswith("backup:restore:"):
            self.ask_restore(action[len("backup:restore:"):])
        elif action.startswith("backup:delete:"):
            self.ask_delete_backup(action[len("backup:delete:"):])
        elif action == "settings:browse":
            self.browse_game()
        elif action == "settings:detect":
            self.detect_game()
        elif action == "settings:open_mods":
            self.open_mods()
        elif action == "settings:open_log":
            self.open_log()
        elif action == "settings:edit_args":
            self.edit_launch_args()
        elif action == "settings:toggle_keep":
            self.keep_backup = not self.keep_backup
            self.save_config()
            self.render()
        elif action == "settings:save":
            self.save_config()
            self.go("main")
            self.toast("设置已保存")
        elif action == "settings:back":
            self.go("main")

    def _pager(self, page: str, direction: str) -> None:
        if page == "mods":
            total = max(1, (len(self.mods) + 3) // 4)
            if direction == "prev":
                self.mod_page = (self.mod_page - 1) % total
            else:
                self.mod_page = (self.mod_page + 1) % total
            self._set_page("mods", rerender=False)
        else:
            total = max(1, (len(self.backups) + 3) // 4)
            if direction == "prev":
                self.backup_page = (self.backup_page - 1) % total
            else:
                self.backup_page = (self.backup_page + 1) % total
            self._set_page("backups", rerender=False)

    def _set_page(self, page: str, rerender: bool = True) -> None:
        self.page = page
        self.hover = None
        if rerender:
            self.render()

    def go(self, page: str) -> None:
        if self.busy:
            return
        if self.modal:
            self._close_modal()
        self.toast_text = ""
        self._set_page(page if page in PAGES else "main")

    # -- 提示 / 弹窗 ---------------------------------------------------
    def toast(self, text: str, seconds: float = 3.2) -> None:
        self.toast_text = text
        self.toast_seq += 1
        seq = self.toast_seq
        self.render()
        self.root.after(int(seconds * 1000), lambda: self._clear_toast(seq))

    def _clear_toast(self, seq: int) -> None:
        if seq == self.toast_seq and self.toast_text:
            self.toast_text = ""
            self.render()

    def show_modal(self, kind: str, title: str, lines=None, buttons=None,
                   callbacks=None, **extra) -> None:
        self.modal = {
            "kind": kind,
            "title": title,
            "lines": list(lines or []),
            "buttons": list(buttons or []),
            **extra,
        }
        self.modal_callbacks = dict(callbacks or {})
        self.hover = None
        self.render()

    def confirm(self, title: str, lines, on_yes, *, yes="继续",
                danger: bool = False) -> None:
        self.show_modal(
            "confirm", title, lines,
            buttons=[
                {"id": "modal:no", "label": "取消"},
                {"id": "modal:yes", "label": yes, "primary": True,
                 "danger": danger},
            ],
            callbacks={"modal:yes": on_yes},
        )

    def info(self, title: str, lines, on_ok=None) -> None:
        self.show_modal(
            "info", title, lines,
            buttons=[{"id": "modal:ok", "label": "好", "primary": True}],
            callbacks={"modal:ok": on_ok} if on_ok else {},
        )

    def error(self, title: str, message: str, *, on_retry=None,
              retry_label: str = "重试") -> None:
        lines = str(message).splitlines() or [str(message)]
        buttons = [{"id": "modal:no", "label": "关闭"}]
        callbacks = {}
        if on_retry is not None:
            buttons.append({"id": "modal:retry", "label": retry_label,
                            "primary": True})
            callbacks["modal:retry"] = on_retry
        else:
            buttons[0] = {"id": "modal:ok", "label": "好", "primary": True}
        self.show_modal("error", title, lines, buttons, callbacks)

    def _modal_button(self, action: str) -> None:
        if not self.modal:
            return
        if action in ("modal:no", "modal:cancel"):
            self._close_modal()
            return
        callback = self.modal_callbacks.get(action)
        default = self.modal.get("default_id")
        self._close_modal()
        if callback is not None:
            callback()
        elif action in ("modal:yes", "modal:ok", "modal:retry") and default:
            pass

    def _close_modal(self) -> None:
        self.modal = None
        self.modal_callbacks = {}
        self.input_action = None
        self.input_initial = ""
        if self.entry is not None:
            try:
                self.entry.destroy()
            except tk.TclError:
                pass
            self.entry = None
        self.render()

    def input_modal(self, title: str, label: str, initial: str, on_ok,
                    hint: str = "") -> None:
        self.input_initial = str(initial or "")
        self.input_action = on_ok
        self.show_modal(
            "input", title, [],
            buttons=[
                {"id": "modal:no", "label": "取消"},
                {"id": "modal:yes", "label": "保存", "primary": True},
            ],
            callbacks={"modal:yes": self._input_submit},
            label=label, hint=hint,
        )

    def _input_submit(self) -> None:
        value = self.entry.get() if self.entry is not None else self.input_initial
        action = self.input_action
        self._close_modal()
        if action is not None:
            action(value)

    def _entry_return(self, _event) -> str:
        self._input_submit()
        return "break"

    def _entry_escape(self, _event) -> str:
        self._close_modal()
        return "break"

    # -- 键盘 ----------------------------------------------------------
    def _on_escape(self) -> None:
        if self.modal:
            self._close_modal()
        elif self.page != "main":
            self.go("main")

    def _on_enter(self) -> None:
        if self.modal and self.modal.get("kind") != "input":
            default = self.modal.get("default_id")
            if default:
                self._modal_button(default)

    # -- 操作：安装 / 卸载 / 校验 ---------------------------------------
    def _find_mod(self, key: str):
        return next((mod for mod in self.mods if mod.key == key), None)

    def _require_game(self) -> str | None:
        ok, message = core.try_validate_game_dir(self.game_dir)
        if not ok:
            self.error("无法继续", message)
            return None
        return self.game_dir

    def ask_install(self, key: str) -> None:
        mod = self._find_mod(key)
        if mod is None:
            self.error("无法安装", "找不到该 Mod，请刷新后重试。")
            return
        if not mod.valid:
            self.error("Mod 包无效", mod.error or "Mod 包无法读取。")
            return
        game = self._require_game()
        if game is None:
            return
        if self.active_key == mod.key:
            self.info("已经启用", [f"{mod.name} v{mod.version} 已经启用。"])
            return

        replacing = bool(getattr(self.dashboard.game, "installed", False))
        lines = [
            f"将安装 {mod.file_count} 个文件到 Wavetale_Data\\",
            "安装前会自动备份被覆盖的原始文件，失败自动回滚。",
        ]
        if replacing:
            lines.insert(0, "当前已启用其他 Mod，会先停用并恢复原版。")

        def start() -> None:
            def task(log, progress):
                return core.install_mod(game, mod, log=log, progress=progress,
                                        replace=True)
            self._run_task(
                f"正在安装 {mod.name}",
                task,
                lambda result: self._install_done(mod, result),
            )

        self.confirm(f"启用 {mod.name} v{mod.version}？", lines, start,
                     yes="安装" if not replacing else "切换")

    def _install_done(self, mod, result: dict) -> None:
        self.refresh_dashboard()
        self.render()
        lines = [
            f"{mod.name} v{mod.version} 安装完成。",
            f"已安装 {len(result.get('files') or [])} 个文件。",
        ]
        backup = result.get("backup_dir")
        if backup:
            lines.append(f"原文件备份：{backup}")
        if mod.source == "builtin":
            lines.append("请进入游戏：设置 → 语言 → 文本 → 中文（简体）。")
        lines.append("可随时在「备份与恢复」页恢复原版。")
        self.log.write(f"安装完成：{mod.name} v{mod.version}")
        self.info("安装完成", lines)

    def ask_uninstall(self) -> None:
        game = self._require_game()
        if game is None:
            return
        if not core.is_installed(game):
            self.info("无需操作", ["当前没有启用中的 Mod。"])
            return
        record = core.read_install_record(game) or {}
        name = record.get("name") or "当前 Mod"
        version = record.get("version") or "?"
        keep = "会保留本次安装的备份，可稍后从备份页还原。" if self.keep_backup \
            else "本次安装的备份会一起删除（可在设置中改为保留）。"

        def start() -> None:
            def task(log, progress):
                return core.uninstall_mod(game, log=log, progress=progress,
                                          keep_backup=self.keep_backup)
            self._run_task("正在恢复原版", task, self._uninstall_done,
                           on_error=self._uninstall_error)

        self.confirm("停用 Mod 并恢复原版？",
                     [f"当前启用：{name} v{version}",
                      "将把游戏文件恢复为安装前的状态。", keep],
                     start, yes="恢复原版")

    def _uninstall_done(self, result: dict) -> None:
        self.refresh_dashboard()
        self.render()
        lines = ["已恢复为原版文件，安装记录已删除。"]
        if result.get("backup_kept") and result.get("backup_dir"):
            lines.append(f"备份保留在：{result['backup_dir']}")
        else:
            lines.append("本次安装的备份已删除。")
        self.log.write("卸载完成，已恢复原版")
        self.info("已恢复原版", lines)

    def _uninstall_error(self, message: str, details: str) -> None:
        game = self.game_dir

        def force() -> None:
            def task(log, progress):
                return core.uninstall_mod(game, log=log, progress=progress,
                                          keep_backup=True, force=True)
            self._run_task("正在强制恢复", task, self._uninstall_done,
                           on_error=self._uninstall_error)

        self.error(
            "恢复失败",
            message + "\n\n可尝试强制恢复（忽略备份校验），或先在 Steam 中验证游戏文件完整性。",
            on_retry=force, retry_label="强制恢复",
        )

    def ask_verify(self, key: str) -> None:
        mod = self._find_mod(key)
        if mod is None:
            return
        game = self._require_game()
        if game is None:
            return
        installed = self.active_key == mod.key

        def task(log, progress):
            progress(0.15, "校验 Mod 包" if not installed else "读取安装记录")
            if installed:
                result = core.verify_install(game)
                result["target"] = "install"
            else:
                result = core.verify_mod_package(mod)
                result["target"] = "package"
            progress(1.0, "校验完成")
            return result

        self._run_task(f"正在校验 {mod.name}", task, self._verify_done)

    def _verify_done(self, result: dict) -> None:
        target = result.get("target")
        lines = [result.get("summary") or ""]
        if target == "install":
            for item in (result.get("files") or [])[:6]:
                mark = "✓" if item.get("ok") else "✗"
                lines.append(f"{mark}  {item.get('path')}  ·  {item.get('detail')}")
            if result.get("ok"):
                self.info("校验通过", lines)
            else:
                self.error("校验发现问题", "\n".join(line for line in lines if line))
        else:
            if result.get("ok"):
                self.info("Mod 包校验通过", lines)
            else:
                self.error("Mod 包校验失败", "\n".join(lines))

    # -- 操作：导入 / 删除包 --------------------------------------------
    def import_mod(self) -> None:
        if self.busy:
            return
        initial = str(Path.home())
        path = filedialog.askopenfilename(
            parent=self.root, title="选择 Mod 包（.zip）",
            initialdir=initial,
            filetypes=[("Mod 包", "*.zip"), ("所有文件", "*.*")],
        )
        if not path:
            return
        try:
            info = core.load_zip_mod(path, strict=True)
        except Exception as exc:  # noqa: BLE001
            self.error("无法导入 Mod 包", str(exc))
            return

        lines = [
            f"名称：{info.name}",
            f"版本：{info.version}",
            f"文件：{info.file_count} 个 · {core.human_size(info.total_size)}",
        ]
        if info.description:
            lines.append(info.description)

        def do_import() -> None:
            def task(log, progress):
                progress(0.2, "复制 Mod 包")
                mod = core.import_mod_zip(path, log=log)
                progress(1.0, "导入完成")
                return mod
            self._run_task("正在导入 Mod 包", task, self._import_done)

        self.confirm("导入 Mod 包？", lines, do_import, yes="导入")

    def _import_done(self, mod) -> None:
        self.refresh_dashboard()
        self.render()
        self.toast(f"已导入 {mod.name}")
        self.log.write(f"导入 Mod 包：{mod.path}")
        self.info("导入完成", [
            f"{mod.name} v{mod.version} 已加入 Mod 列表。",
            "可以点击「安装」启用它。",
        ])

    def _delete_package(self, mod) -> None:
        if self.active_key == mod.key:
            self.error("无法删除", "该 Mod 正在启用中，请先停用。")
            return

        def task(log, progress):
            progress(0.3, "删除 Mod 包")
            core.delete_mod_package(mod)
            progress(1.0, "已删除")
            return mod

        def done(result) -> None:
            self.refresh_dashboard()
            self.render()
            self.toast("Mod 包已删除")
            self.log.write(f"删除 Mod 包：{result.path}")

        self.confirm("删除 Mod 包？",
                     [f"将从 Mod 目录删除 {mod.name} 的 .zip 文件。",
                      "不会改动游戏文件。"],
                     lambda: self._run_task("正在删除 Mod 包", task, done),
                     yes="删除", danger=True)

    # -- 详情弹窗 -------------------------------------------------------
    def show_mod_details(self, key: str) -> None:
        mod = self._find_mod(key)
        if mod is None:
            return
        lines = [
            f"来源：{mod.source_label}",
            f"版本：{mod.version or '?'}",
        ]
        if mod.built_at:
            lines.append(f"构建时间：{core.friendly_time(mod.built_at)}")
        if mod.path:
            lines.append(f"文件：{core.ellipsize(str(mod.path), 64)}")
        if mod.description:
            lines.append(mod.description)
        lines.append(f"包含 {mod.file_count} 个文件，共 {core.human_size(mod.total_size)}：")
        for item in mod.files[:6]:
            lines.append(f"· {item.path}  ({core.human_size(item.size)})")
        if mod.file_count > 6:
            lines.append(f"… 其余 {mod.file_count - 6} 个文件")
        if mod.error:
            lines.insert(0, f"⚠ {mod.error}")

        buttons = [{"id": "modal:ok", "label": "关闭", "primary": True}]
        callbacks = {}
        if (mod.source == "zip" and mod.imported
                and self.active_key != mod.key):
            buttons.append({"id": "modal:delete", "label": "删除包"})
            callbacks["modal:delete"] = lambda: self._delete_package(mod)
        self.show_modal("info", mod.name, lines, buttons, callbacks)

    def show_backup_details(self, name: str) -> None:
        backup = next((item for item in self.backups if item.name == name), None)
        if backup is None:
            return
        lines = [
            f"时间：{backup.time_label}",
            f"内容：{backup.file_count} 个文件 · {core.human_size(backup.total_size)}",
            f"目录：{core.ellipsize(str(backup.path), 60)}",
        ]
        if backup.is_active:
            lines.append("这是当前启用 Mod 使用的备份；停用后会保留。")
        if backup.error:
            lines.append(f"⚠ {backup.error}")
        else:
            lines.append("恢复前会自动为当前文件再创建一份安全备份。")
        for item in backup.files[:5]:
            path = item.get("path") if isinstance(item, dict) else None
            if path:
                lines.append(f"· {path}")
        buttons = [{"id": "modal:ok", "label": "关闭", "primary": True}]
        callbacks = {}
        if not backup.error:
            buttons.insert(0, {"id": "modal:restore", "label": "恢复此备份"})
            callbacks["modal:restore"] = lambda: self.ask_restore(name)
        self.show_modal("info", f"备份 {backup.time_label}", lines,
                        buttons, callbacks)

    def show_format_help(self) -> None:
        lines = [
            "1. 把 Mod 文件与 manifest.json 打包成 .zip；",
            "2. manifest.json 必须包含 name、version 与 files 列表；",
            "3. files 每项包含 path（Wavetale_Data 根目录下的文件名）、sha256（64 位十六进制）与 size（字节）；",
            "4. 点击「导入 Mod 包」选择 zip，管理器会校验后复制到 Mod 目录；",
            "5. 安装时逐文件校验 SHA256，失败自动回滚，并自动备份原文件。",
        ]
        self.show_modal("info", "Mod 包格式",
                        lines,
                        [{"id": "modal:ok", "label": "知道了", "primary": True}])

    # -- 操作：备份 -------------------------------------------------------
    def ask_restore(self, name: str) -> None:
        backup = next((item for item in self.backups if item.name == name), None)
        if backup is None:
            return
        game = self._require_game()
        if game is None:
            return
        if backup.error:
            self.error("无法恢复", backup.error)
            return
        lines = [
            f"备份时间：{backup.time_label}",
            f"包含 {backup.file_count} 个文件（{core.human_size(backup.total_size)}）",
            "恢复前会先为当前游戏文件创建安全备份。",
            "恢复后安装记录会被清除；如仍需 Mod，请重新安装。",
        ]

        def start() -> None:
            def task(log, progress):
                return core.restore_backup(game, backup, log=log, progress=progress)
            self._run_task("正在恢复备份", task, self._restore_done)

        self.confirm("恢复这个备份？", lines, start, yes="恢复")

    def _restore_done(self, result: dict) -> None:
        self.refresh_dashboard()
        self.render()
        lines = [
            f"已恢复 {len(result.get('restored') or [])} 个文件。",
        ]
        if result.get("removed"):
            lines.append(f"已清理 {len(result['removed'])} 个 Mod 新增文件。")
        if result.get("safety_dir"):
            lines.append(f"恢复前的安全备份：{result['safety_dir']}")
        self.log.write("备份恢复完成")
        self.info("恢复完成", lines)

    def ask_delete_backup(self, name: str) -> None:
        backup = next((item for item in self.backups if item.name == name), None)
        if backup is None:
            return
        if backup.is_active:
            self.error("无法删除", "这是当前启用 Mod 正在使用的备份。请先停用 Mod。")
            return
        game = self._require_game()
        if game is None:
            return

        def do_delete() -> None:
            def task(log, progress):
                progress(0.2, "删除备份目录")
                core.delete_backup(game, backup,
                                   self.dashboard.game.record if self.dashboard else None)
                progress(1.0, "已删除")
                return {"name": backup.name}
            self._run_task("正在删除备份", task, self._delete_backup_done)

        self.confirm("删除备份？",
                     [f"{backup.time_label} · {backup.file_count} 个文件",
                      "备份目录会被永久删除，无法撤销。"],
                     do_delete, yes="删除", danger=True)

    def _delete_backup_done(self, _result) -> None:
        self.refresh_dashboard()
        self.render()
        self.toast("备份已删除")
        self.log.write("删除备份目录")

    # -- 操作：启动 / 打开 -------------------------------------------------
    def launch_game(self) -> None:
        game = self._require_game()
        if game is None:
            return
        try:
            core.launch_game(game, self.launch_args)
        except Exception as exc:  # noqa: BLE001
            self.error("启动失败", str(exc))
            return
        self.log.write("启动游戏")
        self.toast("正在启动 Wavetale …")

    def open_game(self) -> None:
        game = self._require_game()
        if game is None:
            return
        try:
            core.open_game_dir(game)
        except Exception as exc:  # noqa: BLE001
            self.error("无法打开目录", str(exc))

    def open_mods(self) -> None:
        try:
            core.open_mods_dir()
        except Exception as exc:  # noqa: BLE001
            self.error("无法打开 Mod 目录", str(exc))

    def open_backups(self) -> None:
        if not self.game_dir:
            self.error("无法打开", "请先选择游戏目录。")
            return
        root = core.backup_root(self.game_dir)
        if not root.is_dir():
            self.info("还没有备份", ["启用 Mod 后，备份会自动创建在：",
                                    str(root)])
            return
        try:
            core.open_path(root)
        except Exception as exc:  # noqa: BLE001
            self.error("无法打开备份目录", str(exc))

    def open_log(self) -> None:
        try:
            core.open_path(self.log.path)
        except Exception as exc:  # noqa: BLE001
            self.error("无法打开日志", str(exc))

    def open_dev_guide(self) -> None:
        try:
            core.open_dev_guide()
        except Exception as exc:  # noqa: BLE001
            self.error("无法打开开发指南", str(exc))
            return
        self.log.write(f"打开 Mod 开发指南：{core.DEV_GUIDE_URL}")
        self.toast("已在浏览器打开 Mod 开发指南")

    def browse_game(self) -> None:
        initial = self.game_dir or str(Path.home())
        chosen = filedialog.askdirectory(parent=self.root, title="选择 Wavetale 游戏目录",
                                         initialdir=initial)
        if not chosen:
            return
        ok, message = core.try_validate_game_dir(chosen)
        if not ok:
            self.error("目录无效", message)
            return
        self.game_dir = str(Path(chosen))
        self.save_config()
        self.mod_page = 0
        self.backup_page = 0
        self.refresh_dashboard()
        self.render()
        self.toast("游戏目录已更新")

    def detect_game(self) -> None:
        detected = core.detect_game_dir()
        if detected is None:
            self.error("未检测到游戏", "没有在 Steam 库中找到 Wavetale。\n请手动选择包含 Wavetale.exe 的目录。")
            return
        self.game_dir = str(detected)
        self.save_config()
        self.refresh_dashboard()
        self.render()
        self.toast(f"已检测到：{detected}")

    def edit_launch_args(self) -> None:
        def save(value: str) -> None:
            self.launch_args = value.strip()
            self.save_config()
            self.render()
            self.toast("启动参数已保存")

        self.input_modal("编辑启动参数",
                         "启动游戏时附加的命令行参数",
                         self.launch_args, save,
                         hint="例如：-screen-width 1600 -screen-height 900（留空表示不附加）")

    # -- 后台任务 -------------------------------------------------------
    def _run_task(self, title: str, func, on_done, on_error=None) -> None:
        if self.busy:
            return
        self.busy = True
        self.progress = 0.0
        self.progress_label = "准备中 …"
        self.busy_log = []
        self.current_task = title
        self.modal = None
        self.modal_callbacks = {}
        self.hover = None
        self.log.write(title)
        self.render()

        def log(message: str) -> None:
            self.queue.put(("log", message))

        def progress(fraction, message: str = "") -> None:
            self.queue.put(("progress", (fraction, message)))

        def runner() -> None:
            try:
                result = func(log, progress)
                self.queue.put(("done", result))
            except Exception as exc:  # noqa: BLE001
                self.queue.put(("error", (str(exc), traceback.format_exc())))

        threading.Thread(target=runner, daemon=True).start()
        self._task_done_callback = on_done
        self._task_error_callback = on_error

    def _poll(self) -> None:
        if self._destroyed:
            return
        try:
            while True:
                kind, payload = self.queue.get_nowait()
                if kind == "log":
                    self._on_task_log(payload)
                elif kind == "progress":
                    fraction, message = payload
                    self.progress = max(0.0, min(1.0, float(fraction)))
                    if message:
                        self.progress_label = message
                    self._render_progress()
                elif kind == "done":
                    self._finish_task(payload)
                elif kind == "error":
                    self._fail_task(payload[0], payload[1])
        except queue.Empty:
            pass
        except Exception:  # noqa: BLE001
            self.log.write("处理后台事件失败：\n" + traceback.format_exc())
        self.root.after(50, self._poll)

    def _on_task_log(self, message: str) -> None:
        self.log.write(message)
        self.busy_log.append(message)
        if len(self.busy_log) > 20:
            del self.busy_log[:-20]
        self._render_progress(force=True)

    def _render_progress(self, force: bool = False) -> None:
        if not self.busy:
            return
        now = time.time()
        if force or now - self.last_render > 0.08:
            self.render()

    def _finish_task(self, result) -> None:
        callback = getattr(self, "_task_done_callback", None)
        self.busy = False
        self.progress = 1.0
        self.progress_label = "完成"
        self.refresh_dashboard()
        self.render()
        self._task_done_callback = None
        self._task_error_callback = None
        if callback is not None:
            callback(result)

    def _fail_task(self, message: str, details: str) -> None:
        callback = getattr(self, "_task_error_callback", None)
        self.busy = False
        self.progress_label = "失败"
        self.log.write(f"{self.current_task} 失败：{message}")
        if details and os.environ.get("WAVETALE_MM_DEBUG"):
            self.log.write(details)
        self.refresh_dashboard()
        self._task_done_callback = None
        self._task_error_callback = None
        if callback is not None:
            callback(message, details)
        else:
            self.error("操作失败", message)

    def _manual_refresh(self) -> None:
        if self.busy:
            return
        self.refresh_dashboard()
        self.render()
        self.toast("已刷新")

    # -- 关闭 -----------------------------------------------------------
    def _on_close(self) -> None:
        if self._destroyed:
            return
        if self.busy:
            self.info("操作进行中",
                      ["安装 / 恢复 / 校验仍在进行，请等待完成后再关闭窗口。",
                       "强制中断可能导致游戏文件处于中间状态。"])
            return
        self._destroy()

    def _destroy(self) -> None:
        self.save_config()
        self._destroyed = True
        try:
            self.root.destroy()
        except tk.TclError:
            pass


# --------------------------------------------------------------------------
# DPI
# --------------------------------------------------------------------------

def _compute_scale(root: tk.Tk) -> float:
    try:
        dpi = float(root.winfo_fpixels("1i"))
    except Exception:  # noqa: BLE001
        dpi = 96.0
    scale = max(1.0, min(1.6, dpi / 96.0))
    try:
        screen_w = root.winfo_screenwidth()
        screen_h = root.winfo_screenheight()
        scale = min(scale, screen_w * 0.94 / 1000.0, screen_h * 0.90 / 680.0)
    except Exception:  # noqa: BLE001
        pass
    # 取整到 0.05，保证像素清晰
    return max(1.0, round(scale * 20) / 20)


def enable_dpi_awareness() -> None:
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            ctypes.windll.user32.SetProcessDPIAware()  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass


def run_gui(payload_path: Path | None, game_override: str | None = None,
            initial_page: str = "main", scale: float | None = None) -> int:
    enable_dpi_awareness()
    root = tk.Tk()
    root.withdraw()
    app = App(root, payload_path, game_override=game_override,
              initial_page=initial_page, scale=scale)
    root.deiconify()
    root.update_idletasks()
    root.lift()
    root.attributes("-topmost", True)
    root.after(120, lambda: root.attributes("-topmost", False))
    root.mainloop()
    return 0
