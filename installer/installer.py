"""Wavetale 简体中文汉化安装器 —— 单文件窗口程序入口。

用法：
  python installer/installer.py                  # 开发模式 GUI
  python installer/installer.py --selftest out.json
  Wavetale_CHS_Setup.exe                         # 发布版 GUI
  Wavetale_CHS_Setup.exe --selftest out.json     # 发布版自检（无窗口）
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import install_core as core
import selftest

APP_TITLE = "Wavetale 简体中文汉化安装器"
APP_VERSION = "1.0.0"
FONT_FAMILY = "Microsoft YaHei UI"


# --------------------------------------------------------------------------
# payload 定位
# --------------------------------------------------------------------------

def _is_payload(path: Path) -> bool:
    if path.is_dir():
        return (path / "manifest.json").is_file()
    return path.is_file() and path.suffix.lower() == ".zip"


def resolve_payload(explicit: str | None = None) -> Path | None:
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get("WAVETALE_CHS_PAYLOAD")
    if env:
        candidates.append(Path(env).expanduser())

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        base = Path(meipass)
        # --add-data "payload.zip;payload" -> <MEIPASS>/payload/payload.zip
        candidates.extend([
            base / "payload" / "payload.zip",
            base / "payload.zip",
            base / "payload",
        ])

    here = Path(__file__).resolve().parent
    repo = here.parent
    candidates.extend([
        repo / "dist" / "payload.zip",
        repo / ".build" / "installer_test" / "payload.zip",
        here / "payload.zip",
    ])

    for candidate in candidates:
        try:
            if _is_payload(candidate):
                return candidate
        except OSError:
            continue
    return None


# --------------------------------------------------------------------------
# 图形界面
# --------------------------------------------------------------------------

class InstallerApp:
    def __init__(self, root: tk.Tk, payload_path: Path):
        self.root = root
        self.payload_path = payload_path
        self.payload: core.Payload | None = None
        self.queue: queue.Queue = queue.Queue()
        self.busy = False
        self.current_action = ""

        self.path_var = tk.StringVar()
        self.status_var = tk.StringVar(value="准备就绪")
        self.info_var = tk.StringVar(value="安装数据加载中 ...")
        self.state_var = tk.StringVar(value="当前状态：未检测到汉化安装")
        self.keep_backup_var = tk.BooleanVar(value=True)
        self.progress_var = tk.DoubleVar(value=0.0)

        self._build_ui()
        self._load_payload()
        self._auto_detect(silent=True)
        self._refresh_state()
        self.root.after(80, self._poll_queue)

    # -- 界面 ---------------------------------------------------------
    def _build_ui(self) -> None:
        self.root.title(APP_TITLE)
        self.root.minsize(760, 560)
        self.root.geometry("880x660")
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(5, weight=1)

        style = ttk.Style(self.root)
        for theme in ("vista", "winnative", "clam"):
            if theme in style.theme_names():
                style.theme_use(theme)
                break
        style.configure("Header.TLabel", font=(FONT_FAMILY, 19, "bold"))
        style.configure("Sub.TLabel", font=(FONT_FAMILY, 9), foreground="#5a6472")
        style.configure("State.TLabel", font=(FONT_FAMILY, 9), foreground="#1d4ed8")
        style.configure("Info.TLabel", font=(FONT_FAMILY, 9), foreground="#374151")
        style.configure("Action.TButton", font=(FONT_FAMILY, 10, "bold"), padding=(16, 6))

        pad = {"padx": 16}

        header = ttk.Frame(self.root)
        header.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 4))
        header.columnconfigure(0, weight=1)
        ttk.Label(header, text="Wavetale 简体中文汉化", style="Header.TLabel").grid(
            row=0, column=0, sticky="w")
        ttk.Label(
            header,
            text="单文件安装器 · 自动备份原文件 · 可随时恢复原版；安装后请在游戏内 设置 → 语言 中选择「简体中文」。",
            style="Sub.TLabel",
        ).grid(row=1, column=0, sticky="w", pady=(2, 0))

        ttk.Separator(self.root).grid(row=1, column=0, sticky="ew")

        # 路径行
        path_frame = ttk.Frame(self.root)
        path_frame.grid(row=2, column=0, sticky="ew", padx=16, pady=(14, 2))
        path_frame.columnconfigure(1, weight=1)
        ttk.Label(path_frame, text="游戏目录", font=(FONT_FAMILY, 10)).grid(
            row=0, column=0, padx=(0, 8))
        self.path_entry = ttk.Entry(path_frame, textvariable=self.path_var)
        self.path_entry.grid(row=0, column=1, sticky="ew", ipady=3)
        self.detect_btn = ttk.Button(path_frame, text="自动检测", command=self._auto_detect)
        self.detect_btn.grid(row=0, column=2, padx=(8, 0))
        self.browse_btn = ttk.Button(path_frame, text="浏览 ...", command=self._browse)
        self.browse_btn.grid(row=0, column=3, padx=(6, 0))

        # 信息行
        info_frame = ttk.Frame(self.root)
        info_frame.grid(row=3, column=0, sticky="ew", padx=16, pady=(6, 2))
        info_frame.columnconfigure(0, weight=1)
        ttk.Label(info_frame, textvariable=self.info_var, style="Info.TLabel").grid(
            row=0, column=0, sticky="w")
        ttk.Label(info_frame, textvariable=self.state_var, style="State.TLabel").grid(
            row=1, column=0, sticky="w", pady=(2, 0))

        # 进度
        progress_frame = ttk.Frame(self.root)
        progress_frame.grid(row=4, column=0, sticky="ew", padx=16, pady=(8, 6))
        progress_frame.columnconfigure(0, weight=1)
        self.progress = ttk.Progressbar(
            progress_frame, variable=self.progress_var, maximum=100.0, mode="determinate")
        self.progress.grid(row=0, column=0, sticky="ew")
        ttk.Label(progress_frame, textvariable=self.status_var, style="Sub.TLabel").grid(
            row=1, column=0, sticky="w", pady=(3, 0))

        # 日志
        log_frame = ttk.LabelFrame(self.root, text=" 日志 ")
        log_frame.grid(row=5, column=0, sticky="nsew", padx=16, pady=(4, 8))
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        self.log_text = tk.Text(
            log_frame, height=14, wrap="word", font=(FONT_FAMILY, 9),
            background="#0f172a", foreground="#dbeafe", insertbackground="#dbeafe",
            relief="flat", padx=8, pady=6,
        )
        self.log_text.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=6)
        scroll = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        scroll.grid(row=0, column=1, sticky="ns", padx=(0, 6), pady=6)
        self.log_text.configure(yscrollcommand=scroll.set, state="disabled")
        self.log_text.tag_configure("warn", foreground="#fbbf24")
        self.log_text.tag_configure("error", foreground="#f87171")
        self.log_text.tag_configure("ok", foreground="#4ade80")

        # 底部按钮
        bottom = ttk.Frame(self.root)
        bottom.grid(row=6, column=0, sticky="ew", padx=16, pady=(0, 14))
        bottom.columnconfigure(0, weight=1)
        self.keep_backup_check = ttk.Checkbutton(
            bottom, text="卸载时保留备份目录", variable=self.keep_backup_var)
        self.keep_backup_check.grid(row=0, column=0, sticky="w")

        self.uninstall_btn = ttk.Button(
            bottom, text="卸载 / 恢复原版", command=self._on_uninstall)
        self.uninstall_btn.grid(row=0, column=1, padx=(8, 0))
        self.install_btn = ttk.Button(
            bottom, text="安装汉化", style="Action.TButton", command=self._on_install)
        self.install_btn.grid(row=0, column=2, padx=(8, 0))
        self.exit_btn = ttk.Button(bottom, text="退出", command=self._on_close)
        self.exit_btn.grid(row=0, column=3, padx=(8, 0))

        self.path_entry.bind("<FocusOut>", lambda _e: self._refresh_state())
        self.path_entry.bind("<Return>", lambda _e: self._refresh_state())
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # -- 日志 / 状态 ---------------------------------------------------
    def log(self, message: str) -> None:
        tag = ""
        if "失败" in message or "错误" in message:
            tag = "error"
        elif "警告" in message:
            tag = "warn"
        elif message.startswith("安装完成") or message.startswith("恢复原版完成"):
            tag = "ok"
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{time.strftime('%H:%M:%S')}] {message}\n", tag)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _set_busy(self, busy: bool, status: str | None = None) -> None:
        self.busy = busy
        state = "disabled" if busy else "normal"
        for widget in (self.install_btn, self.uninstall_btn, self.detect_btn,
                       self.browse_btn, self.keep_backup_check):
            widget.configure(state=state)
        self.path_entry.configure(state=state)
        self.exit_btn.configure(state="disabled" if busy else "normal")
        if status is not None:
            self.status_var.set(status)

    def _refresh_state(self) -> None:
        path = self.path_var.get().strip()
        if not path:
            self.state_var.set("当前状态：未选择游戏目录")
            return
        ok, message = core.try_validate_game_dir(path)
        if not ok:
            self.state_var.set("当前状态：目录无效")
            return
        record = core.read_install_record(path)
        if record:
            version = record.get("version", "未知")
            installed_at = str(record.get("installed_at", ""))[:19].replace("T", " ")
            self.state_var.set(f"当前状态：已安装汉化 v{version}（{installed_at}）")
        else:
            self.state_var.set("当前状态：原版（未安装汉化）")

    def _load_payload(self) -> None:
        try:
            self.payload = core.load_payload(self.payload_path)
        except Exception as exc:  # noqa: BLE001
            self.payload = None
            self.info_var.set(f"安装数据加载失败：{exc}")
            self.log(f"安装数据加载失败：{exc}")
            return
        parts = [f"安装数据：{self.payload.name} v{self.payload.version}",
                 f"{len(self.payload.files)} 个文件"]
        if self.payload.built_at:
            parts.append(f"构建于 {self.payload.built_at[:10]}")
        if getattr(sys, "frozen", False):
            parts.append("单文件版")
        self.info_var.set(" · ".join(parts))
        self.log(f"已加载安装数据：{self.payload_path}")
        self.log(f"版本 {self.payload.version}，文件：" + ", ".join(self.payload.file_names()))
        if self.payload.skipped:
            self.log("[警告] 以下 manifest 文件不受支持，已忽略：" + ", ".join(self.payload.skipped))

    # -- 路径选择 ------------------------------------------------------
    def _auto_detect(self, silent: bool = False) -> None:
        path = core.detect_game_dir()
        if path is not None:
            self.path_var.set(str(path))
            self.log(f"自动检测到游戏目录：{path}")
            self._refresh_state()
            return
        if self.busy:
            return
        self.log("[警告] 未能自动检测到 Wavetale，请手动选择游戏目录。")
        if not silent:
            messagebox.showwarning(
                APP_TITLE,
                "未能自动检测到 Wavetale。\n\n"
                "请点击“浏览 ...”手动选择游戏根目录（包含 Wavetale.exe 的目录）。",
            )

    def _browse(self) -> None:
        initial = self.path_var.get().strip() or str(Path.home())
        chosen = filedialog.askdirectory(title="选择 Wavetale 游戏目录", initialdir=initial)
        if not chosen:
            return
        ok, message = core.try_validate_game_dir(chosen)
        if not ok:
            messagebox.showerror(APP_TITLE, message)
            return
        self.path_var.set(str(Path(chosen)))
        self.log(f"已选择游戏目录：{chosen}")
        self._refresh_state()

    # -- 安装 ----------------------------------------------------------
    def _on_install(self) -> None:
        if self.busy:
            return
        if self.payload is None:
            messagebox.showerror(APP_TITLE, "安装数据未加载，无法安装。")
            return
        path = self.path_var.get().strip()
        ok, message = core.try_validate_game_dir(path)
        if not ok:
            messagebox.showerror(APP_TITLE, message)
            return
        game = Path(path)

        action = "install"
        if core.is_installed(game):
            if not messagebox.askyesno(
                APP_TITLE,
                "检测到已经安装过汉化。\n\n是否先恢复原版，然后再重新安装？",
            ):
                return
            action = "reinstall"

        self.current_action = action
        self.progress_var.set(0.0)
        self._set_busy(True, "正在安装 ...")

        def task() -> dict:
            log = lambda m: self.queue.put(("log", m, None))  # noqa: E731
            progress = lambda f, m: self.queue.put(("progress", (f, m), None))  # noqa: E731
            if action == "reinstall":
                self.queue.put(("log", "重新安装：先恢复原版文件 ...", None))
                core.uninstall(game, log=log, progress=progress, keep_backup=False)
            result = core.install(game, self.payload, log=log, progress=progress)
            result["action"] = "install"
            return result

        self._start_worker(task)

    # -- 卸载 ----------------------------------------------------------
    def _on_uninstall(self) -> None:
        if self.busy:
            return
        path = self.path_var.get().strip()
        ok, message = core.try_validate_game_dir(path)
        if not ok:
            messagebox.showerror(APP_TITLE, message)
            return
        game = Path(path)
        if not core.is_installed(game):
            messagebox.showinfo(APP_TITLE, "当前目录没有安装记录，无需恢复。")
            return
        record = core.read_install_record(game) or {}
        if not messagebox.askyesno(
            APP_TITLE,
            f"将把游戏恢复为原版（安装版本 v{record.get('version', '未知')}）。\n\n"
            "是否继续？",
        ):
            return

        self.current_action = "uninstall"
        self.progress_var.set(0.0)
        self._set_busy(True, "正在恢复原版 ...")
        keep_backup = bool(self.keep_backup_var.get())

        def task(force: bool = False) -> dict:
            log = lambda m: self.queue.put(("log", m, None))  # noqa: E731
            progress = lambda f, m: self.queue.put(("progress", (f, m), None))  # noqa: E731
            result = core.uninstall(game, log=log, progress=progress,
                                    keep_backup=keep_backup, force=force)
            result["action"] = "uninstall"
            return result

        self._task_uninstall = task
        self._start_worker(task)

    # -- 工作线程 ------------------------------------------------------
    def _start_worker(self, func) -> None:
        def runner():
            try:
                result = func()
                self.queue.put(("done", result, None))
            except Exception as exc:  # noqa: BLE001
                self.queue.put(("error", None, (str(exc), traceback.format_exc())))

        threading.Thread(target=runner, daemon=True).start()

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload, extra = self.queue.get_nowait()
                if kind == "log":
                    self.log(payload)
                elif kind == "progress":
                    fraction, message = payload
                    self.progress_var.set(max(0.0, min(1.0, float(fraction))) * 100.0)
                    if message:
                        self.status_var.set(message)
                elif kind == "done":
                    self._on_task_done(payload or {})
                elif kind == "error":
                    self._on_task_error(extra[0], extra[1])
        except queue.Empty:
            pass
        self.root.after(80, self._poll_queue)

    def _on_task_done(self, result: dict) -> None:
        self.progress_var.set(100.0)
        self._set_busy(False, "完成")
        action = result.get("action") or self.current_action
        self._refresh_state()
        if action == "install":
            version = result.get("version", "")
            backup = result.get("backup_dir")
            detail = f"汉化 v{version} 安装完成！\n\n请在游戏内：设置 → 语言 → 选择「简体中文」。\n"
            if backup:
                detail += f"\n原文件已备份到：\n{backup}\n"
            detail += "\n如需还原，请点击“卸载 / 恢复原版”。"
            messagebox.showinfo("安装完成", detail)
            self.log("安装完成，请在游戏设置中选择「简体中文」。")
        elif action == "uninstall":
            detail = "已恢复为原版文件。"
            if result.get("backup_kept") and result.get("backup_dir"):
                detail += f"\n\n备份目录已保留：\n{result['backup_dir']}"
            messagebox.showinfo("恢复完成", detail)

    def _on_task_error(self, message: str, details: str) -> None:
        self._set_busy(False, "操作失败")
        self.log(f"操作失败：{message}")
        if details and os.environ.get("WAVETALE_CHS_DEBUG"):
            self.log(details)
        self._refresh_state()

        if self.current_action == "uninstall" and hasattr(self, "_task_uninstall"):
            if messagebox.askyesno(
                "恢复失败",
                f"{message}\n\n是否尝试强制恢复（忽略备份校验）？",
                icon="warning",
            ):
                self.progress_var.set(0.0)
                self._set_busy(True, "正在强制恢复 ...")
                task = self._task_uninstall
                self._start_worker(lambda: task(force=True))
                return
        messagebox.showerror("操作失败", message)

    # -- 关闭 ----------------------------------------------------------
    def _on_close(self) -> None:
        if self.busy:
            if not messagebox.askyesno(APP_TITLE, "当前操作尚未完成，确定要退出吗？"):
                return
        self.root.destroy()


# --------------------------------------------------------------------------
# 自检 / 入口
# --------------------------------------------------------------------------

def _write_selftest_result(path: str, result: dict) -> None:
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if path in ("-", ""):
        try:
            print(text)
        except Exception:
            pass
        return
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")


def run_selftest(payload_path: Path | None, out_path: str) -> int:
    if payload_path is None:
        result = {
            "ok": False,
            "error": "未找到 payload",
            "frozen": bool(getattr(sys, "frozen", False)),
            "argv": sys.argv,
        }
        _write_selftest_result(out_path, result)
        return 1

    work = tempfile.mkdtemp(prefix="wavetale_chs_selftest_")
    try:
        result = selftest.run_self_test(payload_path, work_root=work, log=None)
    except Exception as exc:  # noqa: BLE001
        result = {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(),
        }
    result["frozen"] = bool(getattr(sys, "frozen", False))
    result["executable"] = sys.executable
    result["payload_resolved"] = str(payload_path)
    result["installer_version"] = APP_VERSION
    _write_selftest_result(out_path, result)
    return 0 if result.get("ok") else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=APP_TITLE, add_help=True)
    parser.add_argument("--selftest", nargs="?", const="-", default=None,
                        help="运行自检并写出 JSON 结果（不打开窗口）")
    parser.add_argument("--payload", default=None, help="指定 payload.zip 或 payload 目录")
    args = parser.parse_args(argv)

    payload_path = resolve_payload(args.payload)

    if args.selftest is not None:
        return run_selftest(payload_path, args.selftest)

    # DPI 感知，避免高分屏模糊
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
    except Exception:
        pass

    root = tk.Tk()
    root.withdraw()
    if payload_path is None:
        messagebox.showerror(
            APP_TITLE,
            "未找到安装数据（payload.zip）。\n\n"
            "请确认安装器文件完整，或重新下载。\n"
            f"程序位置：{sys.executable}",
        )
        root.destroy()
        return 1

    app = InstallerApp(root, payload_path)
    root.deiconify()
    root.update_idletasks()
    width, height = 880, 660
    x = (root.winfo_screenwidth() - width) // 2
    y = max(0, (root.winfo_screenheight() - height) // 2 - 30)
    root.geometry(f"{width}x{height}+{x}+{y}")
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
