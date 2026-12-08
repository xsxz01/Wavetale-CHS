"""安装器自检：在临时目录构造假游戏，完整跑一遍安装 / 卸载 / 回滚 / 损坏数据流程。

只使用标准库与 install_core。被两处复用：
  * .build/installer_test/run_tests.py（开发期测试）
  * Wavetale_CHS_Setup.exe --selftest <out.json>（构建后验证内嵌 payload）
"""

from __future__ import annotations

import json
import shutil
import tempfile
import time
import zipfile
from pathlib import Path

import install_core as core

# 假游戏里只放这两个原文件，另外两个由安装器新建，覆盖两条分支。
FAKE_ORIGINALS = ("resources.assets", "globalgamemanagers")


def _make_fake_game(root: Path) -> Path:
    game = root / "fake_game"
    data = game / core.DATA_DIR
    data.mkdir(parents=True, exist_ok=True)
    (game / core.GAME_EXE).write_bytes(b"MZ fake Wavetale executable\n" * 8)
    for name in FAKE_ORIGINALS:
        body = (f"ORIGINAL {name}\n").encode("utf-8") * 64
        (data / name).write_bytes(body)
    return game


def _file_sha(path: Path) -> str | None:
    return core.sha256_file(path) if path.is_file() else None


def run_self_test(payload_source, work_root=None, log=None, cleanup: bool = True) -> dict:
    """执行自检并返回结果字典。不抛异常（除极端情况），便于写结果文件。"""
    started = time.time()
    result: dict = {
        "ok": True,
        "checks": [],
        "warnings": [],
        "payload": str(payload_source),
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }

    def add(name: str, ok: bool, detail: str = "") -> None:
        result["checks"].append({"name": name, "ok": bool(ok), "detail": str(detail)})
        if not ok:
            result["ok"] = False
        if log is not None:
            mark = "通过" if ok else "失败"
            log(f"[{mark}] {name}" + (f"  —  {detail}" if detail else ""))

    work = Path(work_root) if work_root else Path(tempfile.mkdtemp(prefix="wt_chs_selftest_"))
    work.mkdir(parents=True, exist_ok=True)
    result["work_dir"] = str(work)

    try:
        payload = core.load_payload(payload_source)
    except Exception as exc:  # noqa: BLE001 - 自检需要报告所有异常
        add("加载 payload", False, exc)
        result["error"] = str(exc)
        result["elapsed_seconds"] = round(time.time() - started, 2)
        return result

    result["payload_version"] = payload.version
    result["payload_files"] = payload.file_names()
    add("payload 版本非空", bool(payload.version), payload.version)
    add("payload 至少包含一个文件", bool(payload.files), ", ".join(payload.file_names()))

    expected = {rec["name"]: rec["sha256"] for rec in payload.files}

    # ---------------- 1. 正常安装 -------------------------------------
    game = _make_fake_game(work / "install")
    data = game / core.DATA_DIR
    before = {name: _file_sha(data / name) for name in FAKE_ORIGINALS}
    summary = {}
    try:
        summary = core.install(game, payload, log=None)
        add("安装返回成功", True, f"v{summary.get('version')}")
    except Exception as exc:  # noqa: BLE001
        add("安装返回成功", False, exc)

    installed_ok = True
    for name, digest in expected.items():
        actual = _file_sha(data / name)
        if actual != digest:
            installed_ok = False
            add(f"安装后校验 {name}", False, f"期望 {digest[:12]}… 实际 {(actual or '缺失')[:12]}…")
    add("安装后所有文件 SHA256 正确", installed_ok, f"{len(expected)} 个文件")

    record = core.read_install_record(game)
    add("生成 .chs_install.json", record is not None)
    if isinstance(record, dict):
        add("安装记录版本正确", record.get("version") == payload.version,
            f"{record.get('version')!r}")
        add("安装记录文件数量正确",
            len(record.get("files") or []) == len(expected),
            f"{len(record.get('files') or [])} / {len(expected)}")
        add("安装记录包含备份路径",
            any((rec or {}).get("existed") for rec in (record.get("files") or [])),
            str(record.get("backup_dir")))

    backup_dir = Path(str((record or {}).get("backup_dir") or ""))
    backup_ok = True
    for name, old_digest in before.items():
        backup_file = backup_dir / name
        if not backup_file.is_file() or core.sha256_file(backup_file) != old_digest:
            backup_ok = False
            add(f"备份 {name} 完整", False, str(backup_file))
    add("备份文件与原文件一致", backup_ok, str(backup_dir))
    add("备份清单 backup_manifest.json 存在",
        (backup_dir / core.BACKUP_MANIFEST_NAME).is_file())

    # 已安装时再次安装应被拒绝
    try:
        core.install(game, payload, log=None)
        add("重复安装被拒绝", False, "第二次安装未报错")
    except core.InstallerError:
        add("重复安装被拒绝", True)

    # ---------------- 2. 卸载 / 恢复 ----------------------------------
    try:
        core.uninstall(game, log=None, keep_backup=False)
        add("卸载返回成功", True)
    except Exception as exc:  # noqa: BLE001
        add("卸载返回成功", False, exc)

    restored_ok = True
    for name, old_digest in before.items():
        actual = _file_sha(data / name)
        if actual != old_digest:
            restored_ok = False
            add(f"恢复 {name}", False, f"期望 {old_digest[:12]}… 实际 {(actual or '缺失')[:12]}…")
    add("原文件已恢复（SHA256 一致）", restored_ok)

    new_files_gone = all(not (data / name).exists()
                         for name in expected if name not in FAKE_ORIGINALS)
    add("安装新增的文件已删除", new_files_gone)
    add("安装记录已删除", not core.is_installed(game))
    add("备份目录已按要求删除", not backup_dir.exists(), str(backup_dir))

    # ---------------- 3. 失败回滚 -------------------------------------
    game2 = _make_fake_game(work / "rollback")
    data2 = game2 / core.DATA_DIR
    before2 = {name: _file_sha(data2 / name) for name in FAKE_ORIGINALS}

    def fault(stage, name, index):
        raise RuntimeError(f"模拟故障（{stage}/{name}）")

    try:
        core.install(game2, payload, log=None, _fault=fault)
        add("注入故障后安装抛错", False, "未抛出异常")
    except Exception:  # noqa: BLE001
        add("注入故障后安装抛错", True)

    rollback_ok = all(_file_sha(data2 / name) == before2[name] for name in FAKE_ORIGINALS)
    add("回滚后原文件一致", rollback_ok)
    add("回滚后无安装记录", not core.is_installed(game2))
    leftover = [p.name for p in data2.iterdir() if p.name.endswith(core.TMP_SUFFIX)]
    add("回滚后无临时文件残留", not leftover, ", ".join(leftover))
    add("回滚后新建文件已清理",
        not (data2 / "level3").exists() or "level3" in before2)

    # ---------------- 4. 损坏 payload ---------------------------------
    source = Path(str(payload_source))
    if source.is_file() and zipfile.is_zipfile(source) and source.stat().st_size < 64 * 1024 * 1024:
        bad_zip = work / "corrupted_payload.zip"
        try:
            with zipfile.ZipFile(source) as src, zipfile.ZipFile(
                bad_zip, "w", zipfile.ZIP_DEFLATED
            ) as out:
                infos = [info for info in src.infolist() if not info.is_dir()]
                victim = next(
                    (info for info in infos
                     if info.filename.rsplit("/", 1)[-1] != "manifest.json"),
                    None,
                )
                for info in infos:
                    blob = src.read(info.filename)
                    if victim is not None and info.filename == victim.filename and blob:
                        blob = bytes([blob[0] ^ 0xFF]) + blob[1:]
                    out.writestr(info, blob)
            game3 = _make_fake_game(work / "corrupt")
            data3 = game3 / core.DATA_DIR
            before3 = {name: _file_sha(data3 / name) for name in FAKE_ORIGINALS}
            bad_payload = core.load_payload(bad_zip)
            try:
                core.install(game3, bad_payload, log=None)
                add("损坏 payload 被拒绝", False, "安装未报错")
            except core.PayloadError:
                add("损坏 payload 被拒绝", True)
            except Exception as exc:  # noqa: BLE001
                add("损坏 payload 被拒绝", False, f"异常类型不符：{type(exc).__name__}: {exc}")
            untouched = all(_file_sha(data3 / name) == before3[name]
                            for name in FAKE_ORIGINALS)
            add("损坏 payload 不修改游戏文件", untouched)
            add("损坏 payload 不写安装记录", not core.is_installed(game3))
        except Exception as exc:  # noqa: BLE001
            add("损坏 payload 测试", False, exc)
    else:
        result["warnings"].append("payload 过大或不是 zip，跳过损坏数据测试。")

    # ---------------- 5. 目录校验 / 检测 -------------------------------
    ok, message = core.try_validate_game_dir(game)
    add("有效游戏目录通过校验", ok, message)
    empty = work / "empty_dir"
    empty.mkdir(exist_ok=True)
    ok, message = core.try_validate_game_dir(empty)
    add("无效目录被拒绝", not ok, message)
    detected = core.detect_game_dir()
    add("自动检测结果有效", detected is None or core.try_validate_game_dir(detected)[0],
        str(detected) if detected else "未在本机检测到 Wavetale（允许）")

    result["elapsed_seconds"] = round(time.time() - started, 2)
    result["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")

    if result["ok"] and cleanup:
        shutil.rmtree(work, ignore_errors=True)
        result["work_dir"] = "(已清理)"
    return result


if __name__ == "__main__":
    import sys

    target = sys.argv[1] if len(sys.argv) > 1 else None
    if not target:
        raise SystemExit("用法: python installer/selftest.py <payload.zip|payload_dir>")
    outcome = run_self_test(target, log=print)
    print(json.dumps(outcome, ensure_ascii=False, indent=2))
    raise SystemExit(0 if outcome["ok"] else 1)
