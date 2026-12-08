"""Wavetale 简体中文汉化安装器 —— 核心逻辑（无 Tkinter 依赖，可独立测试）。

职责：
  * Steam 库 / 游戏目录自动检测
  * payload 加载与 SHA256 校验（支持 zip 与目录两种 payload）
  * 安装：备份 -> 复制 -> 校验 -> 写安装记录，失败自动回滚
  * 卸载：按记录恢复备份，删除记录，可选保留备份

payload 约定（dist/payload.zip）：
  manifest.json
  resources.assets
  globalgamemanagers
  level3
  sharedassets0.assets      # 可选，存在才安装

manifest.json 结构见 docs/DATA_SCHEMA.md。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path

APP_ID = "1823930"
GAME_EXE = "Wavetale.exe"
DATA_DIR = "Wavetale_Data"
INSTALL_RECORD_NAME = ".chs_install.json"
BACKUP_ROOT_NAME = ".chs_backup"
BACKUP_MANIFEST_NAME = "backup_manifest.json"

# 安装器只会安装这些文件；manifest 中的其他条目会被跳过并记录警告。
PAYLOAD_FILES = (
    "resources.assets",
    "globalgamemanagers",
    "level3",
    "sharedassets0.assets",
)

TMP_SUFFIX = ".chs_tmp"


class InstallerError(Exception):
    """可展示给用户的错误。"""


class PayloadError(InstallerError):
    """payload 缺失 / 损坏 / manifest 无效。"""


# --------------------------------------------------------------------------
# 小工具
# --------------------------------------------------------------------------

def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            block = f.read(chunk_size)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def human_size(num: int) -> str:
    value = float(num)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} GB"


def _log(log, message: str) -> None:
    if log is not None:
        log(message)


class _Progress:
    """把任意次数的 tick 归一化到 0..1。"""

    def __init__(self, callback, total: int):
        self.cb = callback
        self.total = max(int(total), 1)
        self.done = 0

    def tick(self, message: str = "") -> None:
        self.done += 1
        if self.cb is not None:
            self.cb(min(1.0, self.done / self.total), message)

    def finish(self, message: str = "完成") -> None:
        self.done = self.total
        if self.cb is not None:
            self.cb(1.0, message)


def _now_local() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _atomic_write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".writing")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _safe_basename(name: str) -> str:
    text = str(name).strip().replace("\\", "/")
    base = text.rsplit("/", 1)[-1]
    if not base or base in (".", "..") or any(ch in base for ch in '<>:"|?*'):
        raise InstallerError(f"非法的文件路径：{name!r}")
    return base


# --------------------------------------------------------------------------
# 游戏目录检测
# --------------------------------------------------------------------------

_VDF_PATH_RE = re.compile(r'"path"\s+"((?:[^"\\]|\\.)*)"', re.IGNORECASE)
_VDF_OLD_RE = re.compile(r'^\s*"\d+"\s+"((?:[^"\\]|\\.)*)"', re.MULTILINE)


def _unescape_vdf(text: str) -> str:
    return text.replace("\\\\", "\\").replace("\\/", "/")


def _dedupe_paths(paths) -> list[Path]:
    seen = set()
    out: list[Path] = []
    for raw in paths:
        try:
            p = Path(str(raw))
        except (OSError, ValueError):
            continue
        key = str(p).lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def registry_steam_paths() -> list[Path]:
    """读取注册表中的 Steam 安装目录（HKCU 优先，其次 HKLM）。"""
    found: list[str] = []
    if sys.platform == "win32":
        try:
            import winreg  # type: ignore
        except Exception:
            winreg = None  # type: ignore
        if winreg is not None:
            candidates = (
                (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", ("SteamPath", "InstallPath")),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", ("InstallPath", "SteamPath")),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", ("InstallPath", "SteamPath")),
            )
            for hive, subkey, value_names in candidates:
                try:
                    with winreg.OpenKey(hive, subkey) as key:
                        for value_name in value_names:
                            try:
                                value, _ = winreg.QueryValueEx(key, value_name)
                            except OSError:
                                continue
                            if isinstance(value, str) and value.strip():
                                found.append(value.strip().strip('"'))
                except OSError:
                    continue
    return [p for p in _dedupe_paths(found) if p.exists()]


def _parse_libraryfolders(vdf: Path) -> list[Path]:
    try:
        text = vdf.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return []
    raw: list[str] = []
    raw.extend(_VDF_PATH_RE.findall(text))
    # 旧版 libraryfolders.vdf: "1"  "D:\\SteamLibrary"
    raw.extend(_VDF_OLD_RE.findall(text))
    return [Path(_unescape_vdf(item)) for item in raw if item and item.strip()]


def find_steam_libraries() -> list[Path]:
    """返回所有 Steam 库根目录（含 Steam 自身目录），只返回真实存在的目录。"""
    result: list[Path] = []
    queue: list[Path] = []
    seen: set[str] = set()

    seeds = registry_steam_paths()
    if not seeds:
        # 注册表不可用时的兜底猜测（仅常见路径）
        for guess in (
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Steam",
        ):
            if guess.exists():
                seeds.append(guess)

    for seed in seeds:
        if seed.exists():
            key = str(seed).lower()
            if key not in seen:
                seen.add(key)
                result.append(seed)
                queue.append(seed)

    while queue:
        current = queue.pop(0)
        for lib in _parse_libraryfolders(current / "steamapps" / "libraryfolders.vdf"):
            key = str(lib).lower()
            if key in seen or not lib.exists():
                continue
            seen.add(key)
            result.append(lib)
            queue.append(lib)

    return result


def detect_game_dir() -> Path | None:
    """在所有 Steam 库中查找 Wavetale，返回第一个有效目录。"""
    for lib in find_steam_libraries():
        candidate = lib / "steamapps" / "common" / "Wavetale"
        ok, _ = try_validate_game_dir(candidate)
        if ok:
            return candidate.resolve()
    return None


def validate_game_dir(path) -> Path:
    p = Path(str(path)).expanduser()
    if not str(path).strip():
        raise InstallerError("请先选择 Wavetale 游戏目录。")
    if not p.exists():
        raise InstallerError(f"目录不存在：{p}")
    if not p.is_dir():
        raise InstallerError(f"不是目录：{p}")
    p = p.resolve()
    if not (p / GAME_EXE).is_file():
        raise InstallerError(f"未找到 {GAME_EXE}，请选择 Wavetale 游戏根目录。")
    if not (p / DATA_DIR).is_dir():
        raise InstallerError(f"未找到 {DATA_DIR} 目录，请选择 Wavetale 游戏根目录。")
    return p


def try_validate_game_dir(path) -> tuple[bool, str]:
    try:
        validate_game_dir(path)
        return True, ""
    except InstallerError as exc:
        return False, str(exc)


# --------------------------------------------------------------------------
# payload
# --------------------------------------------------------------------------

class Payload:
    """只读 payload：zip 文件或包含 manifest.json 的目录。"""

    def __init__(self, source: Path, manifest: dict, kind: str,
                 entries: dict[str, object], skipped: list[str]):
        self.source = source
        self.manifest = manifest
        self.kind = kind
        self.files: list[dict] = []
        self.skipped = skipped
        self._entries = entries
        self._zip: zipfile.ZipFile | None = None
        self._normalize_manifest()

    # -- 构造 ---------------------------------------------------------
    @classmethod
    def load(cls, source) -> "Payload":
        path = Path(str(source)).expanduser()
        if not path.exists():
            raise PayloadError(f"未找到安装数据（payload）：{path}")

        if path.is_dir():
            manifest_path = path / "manifest.json"
            if not manifest_path.is_file():
                raise PayloadError(f"payload 目录缺少 manifest.json：{path}")
            manifest = cls._read_manifest(manifest_path)
            entries: dict[str, object] = {}
            for child in path.rglob("*"):
                if child.is_file():
                    key = child.name
                    if key in entries:
                        raise PayloadError(f"payload 中存在重名文件：{key}")
                    entries[key] = child
            return cls(path, manifest, "dir", entries, [])

        if not path.is_file():
            raise PayloadError(f"payload 不存在：{path}")
        if not zipfile.is_zipfile(path):
            raise PayloadError(f"payload 不是有效的 zip 文件：{path}")

        zf = zipfile.ZipFile(path)
        members = [n for n in zf.namelist() if not n.endswith("/")]
        manifests = [n for n in members if n.rsplit("/", 1)[-1] == "manifest.json"]
        if not manifests:
            zf.close()
            raise PayloadError("payload 中缺少 manifest.json（安装数据不完整）。")
        manifest_name = min(manifests, key=lambda n: n.count("/"))
        try:
            manifest = json.loads(zf.read(manifest_name).decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError) as exc:
            zf.close()
            raise PayloadError(f"manifest.json 解析失败：{exc}") from exc

        entries = {}
        for member in members:
            if member == manifest_name:
                continue
            base = member.rsplit("/", 1)[-1]
            if base in entries:
                zf.close()
                raise PayloadError(f"payload 中存在重名文件：{base}")
            entries[base] = member

        obj = cls(path, manifest, "zip", entries, [])
        obj._zip = zf
        return obj

    @staticmethod
    def _read_manifest(path: Path) -> dict:
        try:
            return json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise PayloadError(f"manifest.json 读取失败：{exc}") from exc

    def _normalize_manifest(self) -> None:
        if not isinstance(self.manifest, dict):
            raise PayloadError("manifest.json 格式无效（应为 JSON 对象）。")

        version = str(self.manifest.get("version") or "").strip()
        if not version:
            raise PayloadError("manifest.json 缺少 version 字段。")

        app_id = str(self.manifest.get("game_appid") or "").strip()
        if app_id and app_id != APP_ID:
            raise PayloadError(
                f"payload 属于其他游戏（AppID {app_id}，期望 {APP_ID}），已拒绝安装。"
            )

        raw_files = self.manifest.get("files")
        if not isinstance(raw_files, list) or not raw_files:
            raise PayloadError("manifest.json 中 files 列表为空。")

        skipped: list[str] = []
        seen: set[str] = set()
        files: list[dict] = []
        for item in raw_files:
            if not isinstance(item, dict):
                raise PayloadError(f"manifest.json 文件条目格式无效：{item!r}")
            raw_path = str(item.get("path") or "")
            name = _safe_basename(raw_path)
            digest = str(item.get("sha256") or "").strip().lower()
            if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                raise PayloadError(f"manifest.json 中 {name} 的 sha256 无效。")
            if name not in PAYLOAD_FILES:
                skipped.append(name)
                continue
            if name in seen:
                raise PayloadError(f"manifest.json 中文件重复：{name}")
            if name not in self._entries:
                raise PayloadError(f"payload 中缺少文件：{name}")
            seen.add(name)
            files.append({"name": name, "sha256": digest})

        if not files:
            raise PayloadError("payload 中没有可安装的文件。")

        order = {name: i for i, name in enumerate(PAYLOAD_FILES)}
        files.sort(key=lambda rec: order.get(rec["name"], 999))
        self.files = files
        self.skipped = skipped

    # -- 属性 ---------------------------------------------------------
    @property
    def version(self) -> str:
        return str(self.manifest.get("version") or "")

    @property
    def name(self) -> str:
        return str(self.manifest.get("name") or "Wavetale 简体中文汉化")

    @property
    def built_at(self) -> str:
        return str(self.manifest.get("built_at") or "")

    def file_names(self) -> list[str]:
        return [rec["name"] for rec in self.files]

    # -- 读取 ---------------------------------------------------------
    def _open_entry(self, name: str):
        entry = self._entries[name]
        if self.kind == "zip":
            assert self._zip is not None
            return self._zip.open(entry)  # type: ignore[arg-type]
        return open(entry, "rb")  # type: ignore[arg-type]

    def extract_to(self, dest, on_file=None) -> list[dict]:
        """解出所有文件到 dest，并逐个校验 SHA256。失败抛 PayloadError。"""
        dest = Path(dest)
        dest.mkdir(parents=True, exist_ok=True)
        out: list[dict] = []
        for rec in self.files:
            name = rec["name"]
            tmp = dest / (name + ".part")
            digest = hashlib.sha256()
            with self._open_entry(name) as src, open(tmp, "wb") as dst:
                while True:
                    block = src.read(1024 * 1024)
                    if not block:
                        break
                    digest.update(block)
                    dst.write(block)
            if digest.hexdigest() != rec["sha256"]:
                try:
                    tmp.unlink()
                except OSError:
                    pass
                raise PayloadError(
                    f"{name} 校验失败，安装数据已损坏。请重新下载汉化安装器。"
                )
            os.replace(tmp, dest / name)
            out.append({"name": name, "sha256": rec["sha256"]})
            if on_file is not None:
                on_file(name)
        return out


def load_payload(source) -> Payload:
    return Payload.load(source)


# --------------------------------------------------------------------------
# 安装记录
# --------------------------------------------------------------------------

def install_record_path(game_dir) -> Path:
    game = Path(str(game_dir))
    return game / DATA_DIR / INSTALL_RECORD_NAME


def is_installed(game_dir) -> bool:
    try:
        return install_record_path(game_dir).is_file()
    except OSError:
        return False


def read_install_record(game_dir) -> dict | None:
    path = install_record_path(game_dir)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


# --------------------------------------------------------------------------
# 安装 / 回滚
# --------------------------------------------------------------------------

def install(game_dir, payload: Payload, log=None, progress=None, _fault=None) -> dict:
    """安装汉化。返回安装摘要；失败会回滚并抛出 InstallerError。

    _fault(stage, name, index) 仅供自动化测试注入故障。
    """
    game = validate_game_dir(game_dir)
    data_dir = game / DATA_DIR
    record_path = data_dir / INSTALL_RECORD_NAME

    if record_path.exists():
        raise InstallerError("检测到已安装记录，请先使用“卸载/恢复原版”再重新安装。")
    if not payload.files:
        raise InstallerError("安装数据中没有可安装的文件。")

    _log(log, f"目标目录：{game}")
    _log(log, f"安装数据：{payload.name} v{payload.version}"
              + (f"（构建于 {payload.built_at}）" if payload.built_at else ""))
    if payload.skipped:
        _log(log, "忽略 manifest 中不受支持的文件：" + ", ".join(payload.skipped))

    n_files = len(payload.files)
    reporter = _Progress(progress, n_files * 3 + 1)

    staging = Path(tempfile.mkdtemp(prefix="wavetale_chs_"))
    records: list[dict] = []
    backup_dir = data_dir / BACKUP_ROOT_NAME / time.strftime("%Y%m%d-%H%M%S")

    try:
        _log(log, "正在解包并校验安装数据 ...")
        payload.extract_to(staging, on_file=lambda name: reporter.tick(f"校验 {name}"))

        # ---- 备份 ----------------------------------------------------
        _log(log, "正在备份将被覆盖的原始文件 ...")
        for rec in payload.files:
            target = data_dir / rec["name"]
            existed = target.is_file()
            entry = {
                "path": rec["name"],
                "existed": existed,
                "backup_name": None,
                "sha256_before": None,
                "sha256_after": rec["sha256"],
            }
            if existed:
                backup_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, backup_dir / rec["name"])
                if sha256_file(backup_dir / rec["name"]) != sha256_file(target):
                    raise InstallerError(f"备份 {rec['name']} 时校验失败，已中止。")
                entry["backup_name"] = rec["name"]
                entry["backup_abs"] = str(backup_dir / rec["name"])
                entry["sha256_before"] = sha256_file(target)
                _log(log, f"  已备份 {rec['name']}")
            else:
                _log(log, f"  {rec['name']} 原本不存在，安装时将新建")
            records.append(entry)
            reporter.tick(f"备份 {rec['name']}" if existed else f"检查 {rec['name']}")

        if backup_dir.exists():
            _atomic_write_json(
                backup_dir / BACKUP_MANIFEST_NAME,
                {
                    "created_at": _now_local(),
                    "game_dir": str(game),
                    "files": [
                        {
                            "path": rec["path"],
                            "existed": rec["existed"],
                            "sha256_before": rec["sha256_before"],
                        }
                        for rec in records
                    ],
                },
            )
            _log(log, f"备份位置：{backup_dir}")

        # ---- 复制 ----------------------------------------------------
        _log(log, "正在安装汉化文件 ...")
        for index, rec in enumerate(payload.files):
            name = rec["name"]
            source = staging / name
            target = data_dir / name
            tmp = data_dir / f".{name}{TMP_SUFFIX}"
            shutil.copyfile(source, tmp)
            digest = sha256_file(tmp)
            if digest != rec["sha256"]:
                raise InstallerError(f"{name} 复制后 SHA256 校验失败，安装已中止。")
            os.replace(tmp, target)
            _log(log, f"  已安装 {name}（{human_size(target.stat().st_size)}）")
            reporter.tick(f"安装 {name}")
            if _fault is not None:
                _fault("copy", name, index)

        # ---- 记录 ----------------------------------------------------
        installed_at = _now_local()
        record = {
            "schema": 1,
            "name": payload.name,
            "version": payload.version,
            "payload_built_at": payload.built_at,
            "installed_at": installed_at,
            "game_dir": str(game),
            "backup_dir": str(backup_dir) if backup_dir.exists() else None,
            "files": [{k: v for k, v in rec.items() if k != "backup_abs"} for rec in records],
        }
        _atomic_write_json(record_path, record)
        _log(log, f"已写入安装记录：{record_path}")
        if _fault is not None:
            _fault("record", None, n_files)

        reporter.finish()
        _log(log, f"安装完成（v{payload.version}）。")
        return {
            "version": payload.version,
            "installed_at": installed_at,
            "files": [rec["path"] for rec in records],
            "backup_dir": str(backup_dir) if backup_dir.exists() else None,
        }

    except Exception:
        _log(log, "安装失败，正在回滚 ...")
        _rollback(data_dir, records, record_path, log)
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _rollback(data_dir: Path, records: list[dict], record_path: Path, log=None) -> None:
    for rec in reversed(records):
        target = data_dir / rec["path"]
        try:
            if rec["existed"]:
                backup_file = Path(rec.get("backup_abs") or "")
                if backup_file.is_file():
                    tmp = data_dir / f".{rec['path']}.restore_tmp"
                    shutil.copy2(backup_file, tmp)
                    os.replace(tmp, target)
                    _log(log, f"  已恢复 {rec['path']}")
                else:
                    _log(log, f"  [警告] 找不到 {rec['path']} 的备份文件，未恢复")
            else:
                if target.exists():
                    target.unlink()
                    _log(log, f"  已删除新建的 {rec['path']}")
        except OSError as exc:
            _log(log, f"  [警告] 恢复 {rec['path']} 失败：{exc}")

    # 清理残留临时文件
    try:
        for leftover in data_dir.glob(f".*{TMP_SUFFIX}"):
            leftover.unlink(missing_ok=True)
        for leftover in data_dir.glob(".*.restore_tmp"):
            leftover.unlink(missing_ok=True)
    except OSError:
        pass

    try:
        record_path.unlink(missing_ok=True)
    except OSError:
        pass
    _log(log, "回滚完成。")


# --------------------------------------------------------------------------
# 卸载 / 恢复
# --------------------------------------------------------------------------

def _backup_dir_from_record(record: dict, data_dir: Path) -> Path:
    raw = record.get("backup_dir")
    if not raw:
        return data_dir / BACKUP_ROOT_NAME
    candidate = Path(str(raw))
    try:
        candidate_resolved = candidate.resolve()
        root_resolved = (data_dir / BACKUP_ROOT_NAME).resolve()
        if os.path.commonpath([str(candidate_resolved), str(root_resolved)]) != str(root_resolved):
            raise InstallerError("安装记录中的备份目录不合法，已拒绝操作。")
    except (OSError, ValueError) as exc:
        raise InstallerError(f"安装记录中的备份目录无效：{raw}") from exc
    return candidate_resolved


def uninstall(game_dir, log=None, progress=None, keep_backup: bool = False,
              force: bool = False, _fault=None) -> dict:
    """恢复原版文件并删除安装记录。keep_backup=True 时保留备份目录。"""
    game = validate_game_dir(game_dir)
    data_dir = game / DATA_DIR
    record_path = data_dir / INSTALL_RECORD_NAME

    if not record_path.is_file():
        raise InstallerError("未找到安装记录（.chs_install.json），当前目录可能没有安装汉化。")

    try:
        record = json.loads(record_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise InstallerError(f"安装记录已损坏，无法自动恢复：{exc}") from exc
    if not isinstance(record, dict):
        raise InstallerError("安装记录格式无效，无法自动恢复。")

    entries = record.get("files")
    if not isinstance(entries, list) or not entries:
        raise InstallerError("安装记录中没有文件列表，无法自动恢复。")

    backup_dir = _backup_dir_from_record(record, data_dir)
    _log(log, f"读取安装记录：{record_path}")
    _log(log, f"安装版本：{record.get('version', '未知')}，安装时间：{record.get('installed_at', '未知')}")

    reporter = _Progress(progress, len(entries) + 2)
    restored: list[str] = []
    removed: list[str] = []

    for entry in entries:
        if not isinstance(entry, dict):
            raise InstallerError("安装记录中的文件条目无效，无法自动恢复。")
        name = _safe_basename(entry.get("path") or "")
        target = data_dir / name
        existed = bool(entry.get("existed"))

        if existed:
            backup_name = _safe_basename(entry.get("backup_name") or name)
            backup_file = backup_dir / backup_name
            expected = str(entry.get("sha256_before") or "").lower() or None

            if not backup_file.is_file():
                if force:
                    _log(log, f"  [警告] 备份缺失，跳过 {name}（强制模式）")
                    reporter.tick(f"跳过 {name}")
                    continue
                raise InstallerError(
                    f"备份文件缺失：{backup_file}\n无法自动恢复。"
                    "可尝试在 Steam 中“验证游戏文件完整性”，或使用强制恢复。"
                )
            actual = sha256_file(backup_file)
            if expected and actual != expected:
                if force:
                    _log(log, f"  [警告] 备份 {name} 校验不一致，仍继续恢复（强制模式）")
                else:
                    raise InstallerError(
                        f"备份文件 {name} 校验失败，可能已损坏。"
                        "可尝试在 Steam 中“验证游戏文件完整性”，或使用强制恢复。"
                    )

            tmp = data_dir / f".{name}.restore_tmp"
            shutil.copy2(backup_file, tmp)
            if expected:
                copied = sha256_file(tmp)
                if copied != expected and not force:
                    tmp.unlink(missing_ok=True)
                    raise InstallerError(f"恢复 {name} 时校验失败。")
            os.replace(tmp, target)
            restored.append(name)
            _log(log, f"  已恢复 {name}")
        else:
            if target.exists():
                target.unlink()
                _log(log, f"  已删除汉化新增的 {name}")
            removed.append(name)

        reporter.tick(f"恢复 {name}" if existed else f"清理 {name}")
        if _fault is not None:
            _fault("uninstall", name, 0)

    record_path.unlink(missing_ok=True)
    _log(log, "已删除安装记录。")
    reporter.tick("删除安装记录")

    backup_kept = False
    backup_root = data_dir / BACKUP_ROOT_NAME
    if backup_dir.exists():
        if keep_backup:
            backup_kept = True
            _log(log, f"已保留备份目录：{backup_dir}")
        else:
            try:
                shutil.rmtree(backup_dir)
                _log(log, f"已删除备份目录：{backup_dir}")
            except OSError as exc:
                backup_kept = True
                _log(log, f"[警告] 删除备份目录失败（已保留）：{exc}")
            try:
                if backup_root.is_dir() and not any(backup_root.iterdir()):
                    backup_root.rmdir()
            except OSError:
                pass

    reporter.finish()
    _log(log, "恢复原版完成。")
    return {
        "restored": restored,
        "removed": removed,
        "backup_kept": backup_kept,
        "backup_dir": str(backup_dir) if backup_kept else None,
    }
