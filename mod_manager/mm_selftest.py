"""Wavetale Mod 管理器 —— 自检（无窗口，可在 exe 内运行）。

覆盖：内嵌 payload、假游戏安装 / 校验 / 卸载、备份恢复、外部 zip 导入、
损坏包拒绝、路径穿越拒绝、备份删除保护、四个页面离屏渲染。
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import mm_core as core

ALL_FILES = ("resources.assets", "globalgamemanagers", "level3",
             "sharedassets0.assets")

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:  # noqa: BLE001
    pass


def _write_stdout(text: str) -> None:
    try:
        sys.stdout.write(text + "\n")
        sys.stdout.flush()
    except Exception:  # noqa: BLE001
        pass


def _make_fake_game(root: Path) -> Path:
    game = root / "fake_game"
    data = game / core.DATA_DIR
    data.mkdir(parents=True, exist_ok=True)
    (game / core.GAME_EXE).write_bytes(b"MZ fake Wavetale executable\n" * 8)
    for name in ALL_FILES:
        (data / name).write_bytes((f"ORIGINAL {name}\n").encode("utf-8") * 256)
    return game


def _sha(path: Path) -> str | None:
    return core.sha256_file(path) if path.is_file() else None


def _rewrite_zip_member(source: Path, target: Path, member: str,
                        mutate) -> None:
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(
            target, "w", zipfile.ZIP_DEFLATED) as out:
        for info in src.infolist():
            blob = src.read(info.filename)
            if info.filename == member:
                blob = mutate(blob)
            out.writestr(info, blob)


def run_self_test(payload_source, work_root=None, log=None,
                  cleanup: bool = True) -> dict:
    started = time.time()
    result: dict = {
        "ok": True,
        "checks": [],
        "warnings": [],
        "payload": str(payload_source),
        "app_version": core.APP_VERSION,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }

    def add(name: str, ok: bool, detail="") -> None:
        result["checks"].append({"name": name, "ok": bool(ok), "detail": str(detail)})
        if not ok:
            result["ok"] = False
        if log is not None:
            log(f"[{'通过' if ok else '失败'}] {name}"
                + (f"  —  {detail}" if detail else ""))

    work = Path(work_root) if work_root else Path(
        tempfile.mkdtemp(prefix="wavetale_mm_selftest_"))
    work.mkdir(parents=True, exist_ok=True)
    result["work_dir"] = str(work)

    old_home = os.environ.get("WAVETALE_MM_HOME")
    os.environ["WAVETALE_MM_HOME"] = str(work / "manager_home")

    try:
        add("版本号为 1.2.0", core.APP_VERSION == "1.2.0", core.APP_VERSION)

        # ---------------- 1. 内置 payload --------------------------------
        try:
            payload = core.load_payload(payload_source)
            add("内置 payload 可加载", True,
                f"v{payload.version} · {len(payload.files)} 个文件")
            builtin = core.load_builtin_mod(payload_source)
            result["payload_version"] = builtin.version
            result["payload_files"] = [item.path for item in builtin.files]
            add("内置 Mod 元数据完整",
                builtin.file_count > 0 and bool(builtin.version),
                f"{builtin.name} v{builtin.version}")
        except Exception as exc:  # noqa: BLE001
            add("内置 payload 可加载", False, exc)
            result["error"] = str(exc)
            result["elapsed_seconds"] = round(time.time() - started, 2)
            return result

        expected = {item.path: item.sha256 for item in builtin.files}

        # ---------------- 2. 内置 Mod 安装 / 校验 / 卸载 ------------------
        game = _make_fake_game(work / "install")
        data = game / core.DATA_DIR
        before = {name: _sha(data / name) for name in ALL_FILES}
        try:
            summary = core.install_mod(game, builtin, log=log)
            add("安装内置 Mod", True, f"v{summary.get('version')}")
        except Exception as exc:  # noqa: BLE001
            add("安装内置 Mod", False, exc)
            summary = {}

        mismatched = [name for name, digest in expected.items()
                      if _sha(data / name) != digest]
        add("安装后文件 SHA256 一致", not mismatched, ", ".join(mismatched))
        record = core.read_install_record(game)
        add("生成安装记录", isinstance(record, dict))
        verify = core.verify_install(game)
        add("校验已安装文件", bool(verify.get("ok")), verify.get("summary"))
        try:
            core.install_mod(game, builtin)
            add("重复安装被拒绝", False, "第二次安装未报错")
        except core.InstallerError:
            add("重复安装被拒绝", True)

        backup_dir = Path(str((record or {}).get("backup_dir") or ""))
        add("自动创建备份目录", backup_dir.is_dir(), backup_dir)
        add("备份包含原文件",
            all((backup_dir / name).is_file() for name in ALL_FILES))

        try:
            core.uninstall_mod(game, keep_backup=True)
            add("卸载内置 Mod", True)
        except Exception as exc:  # noqa: BLE001
            add("卸载内置 Mod", False, exc)
        restored = all(_sha(data / name) == before[name] for name in ALL_FILES)
        add("卸载后原文件恢复", restored)
        add("卸载后删除安装记录", not core.is_installed(game))
        add("卸载后保留备份", backup_dir.is_dir())

        # ---------------- 3. 备份恢复 -------------------------------------
        backups = core.list_backups(game)
        target_backup = next((item for item in backups
                              if item.path.resolve() == backup_dir.resolve()), None)
        add("备份列表可读取", target_backup is not None,
            f"{len(backups)} 份备份")
        if target_backup is not None:
            try:
                restore_result = core.restore_backup(game, target_backup)
                add("从备份恢复", True,
                    f"{len(restore_result.get('restored') or [])} 个文件")
                add("恢复后原文件一致",
                    all(_sha(data / name) == before[name] for name in ALL_FILES))
                safety = Path(str(restore_result.get("safety_dir") or ""))
                add("恢复前创建安全备份", safety.is_dir(), safety)
            except Exception as exc:  # noqa: BLE001
                add("从备份恢复", False, exc)

        # ---------------- 4. 外部 zip 导入 / 安装 -------------------------
        sample_files = {
            "resources.assets": b"MODDED resources.assets\n" * 32,
            "globalgamemanagers": b"MODDED globalgamemanagers\n" * 32,
        }
        sample_zip = core.make_mod_zip(work / "sample_mod.zip", "示例 Mod",
                                       "1.2.3", sample_files,
                                       description="自检用 Mod 包")
        try:
            imported = core.import_mod_zip(sample_zip)
            add("导入外部 Mod 包", imported.path is not None
                and imported.path.is_file(), imported.path)
        except Exception as exc:  # noqa: BLE001
            add("导入外部 Mod 包", False, exc)
            imported = None

        dash = core.load_dashboard(game, payload_source)
        names = {mod.name for mod in dash.mods}
        add("Mod 列表包含内置与导入", "示例 Mod" in names
            and builtin.name in names, ", ".join(sorted(names)))

        if imported is not None:
            try:
                core.install_mod(game, imported, log=log)
                add("安装外部 Mod", True)
                add("外部 Mod 文件已写入",
                    (data / "resources.assets").read_bytes()
                    == sample_files["resources.assets"])
                add("外部 Mod 校验通过",
                    bool(core.verify_install(game).get("ok")))
                record2 = core.read_install_record(game) or {}
                backup2 = Path(str(record2.get("backup_dir") or ""))

                # 当前记录的备份不能删除
                backups = core.list_backups(game, record2)
                active = next((item for item in backups
                               if item.path.resolve() == backup2.resolve()), None)
                if active is not None:
                    try:
                        core.delete_backup(game, active, record2)
                        add("当前备份删除被拒绝", False, "未报错")
                    except core.InstallerError:
                        add("当前备份删除被拒绝", True)

                core.uninstall_mod(game, keep_backup=True)
                add("外部 Mod 卸载恢复",
                    all(_sha(data / name) == before[name] for name in ALL_FILES))
                add("外部 Mod 安装记录已删除", not core.is_installed(game))

                backups = core.list_backups(game, None)
                active = next((item for item in backups
                               if item.path.resolve() == backup2.resolve()), None)
                if active is not None:
                    core.delete_backup(game, active, None)
                add("非活动备份可删除", active is not None and not backup2.exists())
            except Exception as exc:  # noqa: BLE001
                add("安装外部 Mod", False, exc)

        # ---------------- 5. 校验与安全拒绝 -------------------------------
        bad_zip = work / "bad_sha.zip"
        _rewrite_zip_member(sample_zip, bad_zip, "resources.assets",
                            lambda blob: blob[:-1] + b"X")
        bad_info = core.load_zip_mod(bad_zip, strict=False)
        bad_game = _make_fake_game(work / "bad_install")
        bad_data = bad_game / core.DATA_DIR
        bad_before = {name: _sha(bad_data / name) for name in ALL_FILES}
        try:
            core.install_mod(bad_game, bad_info, log=log)
            add("损坏 Mod 包被拒绝", False, "安装未报错")
        except Exception:  # noqa: BLE001
            add("损坏 Mod 包被拒绝", True)
        add("损坏包不修改游戏文件",
            all(_sha(bad_data / name) == bad_before[name] for name in ALL_FILES))
        add("损坏包不写安装记录", not core.is_installed(bad_game))

        traversal = work / "traversal.zip"
        with zipfile.ZipFile(traversal, "w") as zf:
            zf.writestr("manifest.json", json.dumps({
                "name": "bad", "version": "1.0",
                "files": [{"path": "../Wavetale.exe", "sha256": "0" * 64,
                           "size": 1}],
            }))
            zf.writestr("Wavetale.exe", b"x")
        try:
            core.load_zip_mod(traversal)
            add("路径穿越被拒绝", False, "未报错")
        except core.ModPackageError:
            add("路径穿越被拒绝", True)

        no_manifest = work / "no_manifest.zip"
        with zipfile.ZipFile(no_manifest, "w") as zf:
            zf.writestr("resources.assets", b"x")
        try:
            core.load_zip_mod(no_manifest)
            add("缺少 manifest.json 被拒绝", False, "未报错")
        except core.ModPackageError:
            add("缺少 manifest.json 被拒绝", True)

        # ---------------- 6. 配置 / 启动参数 -----------------------------
        config = core.Config(game_dir=str(game), launch_args="-test 1",
                             keep_backup=False)
        core.save_config(config)
        loaded = core.load_config()
        add("配置保存与读取", loaded.game_dir == str(game)
            and loaded.launch_args == "-test 1" and not loaded.keep_backup)
        add("启动参数解析", core.parse_launch_args('"a b" c') == ["a b", "c"],
            core.parse_launch_args('"a b" c'))

        # ---------------- 7. 页面离屏渲染 ---------------------------------
        try:
            import mm_render as ui
            dash = core.load_dashboard(game, payload_source)
            view = ui.View(
                game=dash.game, mods=dash.mods, active_key=dash.active_key,
                backups=dash.backups, payload_version=builtin.version,
                mods_dir=str(core.managed_mods_dir()),
                log_path=str(core.log_path()),
            )
            rendered = []
            for page in ("main", "mods", "backups", "settings"):
                view.page = page
                view.hover = None
                image, regions = ui.render(view)
                if image.size != (1000, 680):
                    raise RuntimeError(f"{page} 尺寸异常：{image.size}")
                if not regions:
                    raise RuntimeError(f"{page} 没有可点击区域")
                if page == "settings":
                    ids = {region.id for region in regions}
                    if "link:dev_guide" not in ids:
                        raise RuntimeError("设置页缺少 Mod 开发指南入口")
                colors = image.resize((80, 54)).getcolors(maxcolors=65536) or []
                if len(colors) < 200:
                    raise RuntimeError(f"{page} 画面疑似空白")
                rendered.append(f"{page}:{len(regions)}")
            view.page = "mods"
            view.modal = {"kind": "confirm", "title": "测试",
                          "lines": ["测试弹窗"], "buttons": [
                              {"id": "modal:no", "label": "取消"},
                              {"id": "modal:yes", "label": "确定", "primary": True}]}
            ui.render(view)
            view.modal = None
            view.busy = True
            view.progress = 0.5
            ui.render(view)
            add("四个页面渲染正常", True, ", ".join(rendered))
        except Exception as exc:  # noqa: BLE001
            add("四个页面渲染正常", False, exc)

        # ---------------- 8. Mod 开发指南 ---------------------------------
        add("开发指南地址正确",
            core.DEV_GUIDE_URL == ("https://github.com/xsxz01/Wavetale-CHS/"
                                   "blob/main/docs/MOD_DEV_GUIDE.md"),
            core.DEV_GUIDE_URL)
        try:
            import mm_render as guide_ui
            probe = guide_ui.View(game=core.get_game_state(game), mods=[builtin],
                                  active_key=None, backups=[],
                                  payload_version=builtin.version)
            found: dict[str, set[str]] = {}
            for page in ("mods", "settings"):
                probe.page = page
                _guide_image, guide_regions = guide_ui.render(probe)
                found[page] = {region.id for region in guide_regions}
            add("开发指南入口可点击",
                "mods:dev_guide" in found["mods"]
                and "link:dev_guide" in found["settings"],
                "管理 Mod / 设置与关于 均有入口")
        except Exception as exc:  # noqa: BLE001
            add("开发指南入口可点击", False, exc)

        result["elapsed_seconds"] = round(time.time() - started, 2)
        result["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        return result
    finally:
        if old_home is None:
            os.environ.pop("WAVETALE_MM_HOME", None)
        else:
            os.environ["WAVETALE_MM_HOME"] = old_home
        if result.get("ok") and cleanup:
            shutil.rmtree(work, ignore_errors=True)
            result["work_dir"] = "(已清理)"
