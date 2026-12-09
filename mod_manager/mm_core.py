"""Wavetale Mod 管理器 —— 核心逻辑（无 Tkinter 依赖，可独立测试）。

设计要点
--------
* 复用 ``installer/install_core.py`` 的检测 / 安装 / 备份 / 回滚 / 卸载逻辑，
  不修改 installer 目录下的任何文件。
* 内置汉化 Mod 直接使用 ``install_core.Payload``（由构建时内嵌的 payload.zip 加载）。
* 外部 ``.zip`` Mod 包由 :class:`ZipModPackage` 适配成与 ``Payload`` 相同的最小接口，
  再交给 ``install_core.install()``，因此同样具备备份、逐文件 SHA256 校验与失败回滚。
* 同一时间只启用一个 Mod：Wavetale 的 Mod 都覆盖同一批 Unity 资源文件，
  串行安装/恢复可以保证备份链清晰、随时可回原版。

Mod 包格式（manifest.json）::

    {
      "name": "示例 Mod",
      "version": "1.0.0",
      "game_appid": "1823930",
      "built_at": "2026-12-09T08:00:00+08:00",
      "description": "可选说明",
      "files": [
        {"path": "resources.assets", "sha256": "<64 hex>", "size": 123456}
      ]
    }

文件 ``path`` 必须是 ``Wavetale_Data`` 根目录下的文件名（不能带子目录 / 盘符 /
``..``），因为安装记录与卸载逻辑以文件名为准。zip 内文件可以放在根目录，
也可以放在 manifest.json 所在目录下。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

# --------------------------------------------------------------------------
# 常量
# --------------------------------------------------------------------------

APP_NAME = "Wavetale Mod 管理器"
APP_VERSION = "1.2.0"
APP_ID = "1823930"
DEV_GUIDE_URL = ("https://github.com/xsxz01/Wavetale-CHS/"
                 "blob/main/docs/MOD_DEV_GUIDE.md")
GAME_EXE = "Wavetale.exe"
DATA_DIR = "Wavetale_Data"
INSTALL_RECORD_NAME = ".chs_install.json"
BACKUP_ROOT_NAME = ".chs_backup"
BACKUP_MANIFEST_NAME = "backup_manifest.json"
BUILTIN_MOD_KEY = "builtin"
INSTALLED_GHOST_KEY = "installed-record"
MANAGER_DIR_NAME = "WavetaleModManager"

MAX_ZIP_FILES = 128
MAX_MANIFEST_BYTES = 2 * 1024 * 1024
MAX_TOTAL_UNCOMPRESSED = 8 * 1024 * 1024 * 1024

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_BAD_NAME_CHARS = set('<>:"|?*')
_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL",
                   *(f"COM{i}" for i in range(1, 10)),
                   *(f"LPT{i}" for i in range(1, 10))}


# --------------------------------------------------------------------------
# 导入 install_core（开发模式加 sys.path；打包后由 PyInstaller 内嵌）
# --------------------------------------------------------------------------

def _candidate_installer_dirs() -> list[Path]:
    here = Path(__file__).resolve().parent
    candidates = [here.parent / "installer"]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "installer")
        candidates.append(Path(meipass))
    return candidates


def _import_install_core():
    for folder in _candidate_installer_dirs():
        if (folder / "install_core.py").is_file() and str(folder) not in sys.path:
            sys.path.insert(0, str(folder))
    import install_core  # noqa: WPS433 - 需要在 sys.path 调整后导入

    return install_core


core = _import_install_core()

# 方便其他模块直接使用（不需要再触碰 core.core）
InstallerError = core.InstallerError
PayloadError = core.PayloadError
load_payload = core.load_payload
try_validate_game_dir = core.try_validate_game_dir
read_install_record = core.read_install_record
is_installed = core.is_installed
install_record_path = core.install_record_path


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------

def human_size(num) -> str:
    try:
        return core.human_size(int(num))
    except Exception:  # noqa: BLE001 - 纯展示，失败时退回简单格式
        return f"{num} B"


def sha256_file(path) -> str:
    return core.sha256_file(Path(path))


def now_text() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def friendly_time(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    text = text.replace("T", " ")
    # 去掉时区尾巴（+0800 / +08:00），保留到秒
    text = re.sub(r"([+-]\d{2}:?\d{2})$", "", text).strip()
    return text[:19]


def ellipsize(text: str, limit: int = 70) -> str:
    text = str(text or "")
    if len(text) <= limit:
        return text
    keep = max(4, (limit - 3) // 2)
    return text[:keep] + "…" + text[-keep:]


def app_home() -> Path:
    """管理器配置 / 日志 / Mod 目录的根位置（可用环境变量覆盖，便于测试）。"""
    override = os.environ.get("WAVETALE_MM_HOME")
    if override:
        path = Path(override).expanduser()
    else:
        base = (os.environ.get("LOCALAPPDATA")
                or os.environ.get("APPDATA")
                or str(Path.home()))
        path = Path(base) / MANAGER_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def managed_mods_dir() -> Path:
    override = os.environ.get("WAVETALE_MM_MODS_DIR")
    path = Path(override).expanduser() if override else app_home() / "mods"
    path.mkdir(parents=True, exist_ok=True)
    return path


def portable_mods_dir() -> Path | None:
    """exe 同级的 mods/ 目录（便携用法，可选）。"""
    base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else None
    if base is None:
        return None
    folder = base / "mods"
    return folder if folder.is_dir() else None


def log_path() -> Path:
    folder = app_home() / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "manager.log"


class ManagerLog:
    """线程安全的日志（文件 + 内存尾部）。"""

    def __init__(self, path: Path | None = None, max_bytes: int = 2 * 1024 * 1024):
        self.path = Path(path) if path else log_path()
        self.max_bytes = max_bytes
        self._lock = threading.Lock()
        self._tail: list[str] = []
        self._prepare()

    def _prepare(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.is_file() and self.path.stat().st_size > self.max_bytes:
                backup = self.path.with_suffix(".1.log")
                try:
                    if backup.exists():
                        backup.unlink()
                    self.path.replace(backup)
                except OSError:
                    pass
        except OSError:
            pass

    def write(self, message: str, level: str = "info") -> None:
        line = f"[{now_text()}] {message}"
        with self._lock:
            self._tail.append(line)
            if len(self._tail) > 400:
                del self._tail[:100]
            try:
                with open(self.path, "a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
            except OSError:
                pass

    def tail(self, count: int = 20) -> list[str]:
        with self._lock:
            return self._tail[-count:]


# --------------------------------------------------------------------------
# 配置
# --------------------------------------------------------------------------

@dataclass
class Config:
    game_dir: str = ""
    launch_args: str = ""
    keep_backup: bool = True

    @property
    def config_path(self) -> Path:
        return app_home() / "config.json"


def load_config(path: Path | None = None) -> Config:
    target = Path(path) if path else app_home() / "config.json"
    config = Config()
    if not target.is_file():
        return config
    try:
        data = json.loads(target.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return config
    if not isinstance(data, dict):
        return config
    config.game_dir = str(data.get("game_dir") or "").strip()
    config.launch_args = str(data.get("launch_args") or "")
    config.keep_backup = bool(data.get("keep_backup", True))
    return config


def save_config(config: Config, path: Path | None = None) -> Path:
    target = Path(path) if path else app_home() / "config.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "game_dir": config.game_dir,
        "launch_args": config.launch_args,
        "keep_backup": bool(config.keep_backup),
        "app_version": APP_VERSION,
        "saved_at": now_text(),
    }
    tmp = target.with_name(target.name + ".writing")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, target)
    return target


# --------------------------------------------------------------------------
# 游戏目录 / 状态
# --------------------------------------------------------------------------

@dataclass
class GameState:
    path: str = ""
    valid: bool = False
    error: str = ""
    installed: bool = False
    record: dict | None = None
    name: str = ""
    version: str = ""
    installed_at: str = ""
    backup_dir: str = ""

    @property
    def label(self) -> str:
        if not self.path:
            return "未选择游戏目录"
        if not self.valid:
            return "游戏目录无效"
        if self.installed:
            return f"已安装 {self.name} v{self.version}".strip()
        return "原版（未启用 Mod）"


def detect_game_dir() -> Path | None:
    return core.detect_game_dir()


def validate_game_dir(path) -> Path:
    return core.validate_game_dir(path)


def get_game_state(path) -> GameState:
    text = str(path or "").strip()
    state = GameState(path=text)
    if not text:
        state.error = "请先选择 Wavetale 游戏目录"
        return state
    ok, message = core.try_validate_game_dir(text)
    if not ok:
        state.error = message
        return state
    state.valid = True
    record = core.read_install_record(text)
    if isinstance(record, dict):
        state.installed = True
        state.record = record
        state.name = str(record.get("name") or "未知 Mod")
        state.version = str(record.get("version") or "?")
        state.installed_at = friendly_time(str(record.get("installed_at") or ""))
        state.backup_dir = str(record.get("backup_dir") or "")
    return state


def resolve_payload(explicit: str | None = None) -> Path | None:
    """定位内置 payload.zip（支持源码目录 / 单文件 exe / --payload 覆盖）。"""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get("WAVETALE_MM_PAYLOAD")
    if env:
        candidates.append(Path(env).expanduser())

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        base = Path(meipass)
        candidates.extend([
            base / "payload" / "payload.zip",
            base / "payload.zip",
            base / "payload",
        ])

    here = Path(__file__).resolve().parent
    repo = here.parent
    exe_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else repo
    candidates.extend([
        repo / "dist" / "payload.zip",
        repo / ".build" / "mod_manager_test" / "payload.zip",
        exe_dir / "payload.zip",
        here / "payload.zip",
    ])

    for candidate in candidates:
        try:
            if candidate.is_dir() and (candidate / "manifest.json").is_file():
                return candidate
            if candidate.is_file() and zipfile.is_zipfile(candidate):
                return candidate
        except OSError:
            continue
    return None


# --------------------------------------------------------------------------
# Mod 描述
# --------------------------------------------------------------------------

@dataclass
class ModFile:
    path: str
    sha256: str
    size: int = 0


@dataclass
class ModInfo:
    key: str
    name: str
    version: str
    files: list[ModFile] = field(default_factory=list)
    source: str = "zip"              # builtin | zip | record
    path: Path | None = None
    built_at: str = ""
    description: str = ""
    error: str = ""
    imported: bool = False
    payload: object | None = None    # install_core.Payload / ZipModPackage

    @property
    def file_count(self) -> int:
        return len(self.files)

    @property
    def total_size(self) -> int:
        return sum(max(0, int(item.size or 0)) for item in self.files)

    @property
    def valid(self) -> bool:
        return not self.error

    @property
    def source_label(self) -> str:
        return {
            "builtin": "内置",
            "zip": "外部 Mod 包",
            "record": "安装记录",
        }.get(self.source, self.source)

    def signature(self) -> set[tuple[str, str]]:
        return {(item.path.lower(), item.sha256.lower()) for item in self.files}


# --------------------------------------------------------------------------
# 内置 payload -> ModInfo
# --------------------------------------------------------------------------

def load_builtin_mod(payload_source) -> ModInfo:
    payload = core.load_payload(payload_source)
    raw = payload.manifest if isinstance(payload.manifest, dict) else {}
    size_by_name: dict[str, int] = {}
    for item in raw.get("files") or []:
        if isinstance(item, dict):
            name = str(item.get("path") or "").rsplit("/", 1)[-1]
            try:
                size_by_name[name] = int(item.get("size") or 0)
            except (TypeError, ValueError):
                size_by_name[name] = 0
    files = [
        ModFile(path=rec["name"], sha256=rec["sha256"],
                size=size_by_name.get(rec["name"], 0))
        for rec in payload.files
    ]
    return ModInfo(
        key=BUILTIN_MOD_KEY,
        name=payload.name,
        version=payload.version,
        files=files,
        source="builtin",
        built_at=payload.built_at,
        description="随管理器分发的简体中文汉化数据包，安装后可在游戏 设置 → 语言 中选择「中文（简体）」。",
        payload=payload,
    )


# --------------------------------------------------------------------------
# 外部 zip Mod 包
# --------------------------------------------------------------------------

class ModPackageError(Exception):
    """Mod 包格式错误（可直接展示给用户）。"""


def _normalize_member(name: str) -> str:
    return str(name).replace("\\", "/").lstrip("/")


def _safe_data_name(raw) -> str:
    """校验 Mod 文件路径：只允许 Wavetale_Data 根目录下的单个文件名。"""
    text = str(raw or "").replace("\\", "/").strip()
    if not text:
        raise ModPackageError("manifest.json 中存在空的文件路径。")
    if text.endswith("/"):
        raise ModPackageError(f"文件路径不能是目录：{text!r}")
    if "/" in text:
        raise ModPackageError(
            f"不支持子目录：{text!r}（Mod 包只能替换 Wavetale_Data 根目录下的文件）")
    if text in (".", "..", "manifest.json"):
        raise ModPackageError(f"非法的文件路径：{text!r}")
    if text.startswith("."):
        raise ModPackageError(f"文件名不能以点开头：{text!r}")
    if any(ch in _BAD_NAME_CHARS for ch in text):
        raise ModPackageError(f"文件名包含非法字符：{text!r}")
    if text.endswith(".") or text.endswith(" "):
        raise ModPackageError(f"文件名不能以点或空格结尾：{text!r}")
    if text.split(".")[0].upper() in _RESERVED_NAMES:
        raise ModPackageError(f"文件名是 Windows 保留名称：{text!r}")
    return text


def _read_zip_manifest(zf: zipfile.ZipFile) -> tuple[dict, str]:
    members = [info for info in zf.infolist() if not info.is_dir()]
    if len(members) > MAX_ZIP_FILES:
        raise ModPackageError(f"Mod 包内文件过多（{len(members)}），上限 {MAX_ZIP_FILES}。")
    manifests = [info for info in members if info.filename.rsplit("/", 1)[-1] == "manifest.json"]
    if not manifests:
        raise ModPackageError("Mod 包中缺少 manifest.json。")
    manifest_info = min(manifests, key=lambda info: info.filename.count("/"))
    if manifest_info.file_size > MAX_MANIFEST_BYTES:
        raise ModPackageError("manifest.json 过大，已拒绝。")
    try:
        manifest = json.loads(zf.read(manifest_info).decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ModPackageError(f"manifest.json 解析失败：{exc}") from exc
    if not isinstance(manifest, dict):
        raise ModPackageError("manifest.json 必须是 JSON 对象。")
    base_dir = manifest_info.filename.rsplit("/", 1)[0] if "/" in manifest_info.filename else ""
    return manifest, base_dir


class ZipModPackage:
    """把外部 zip 包适配成 ``install_core.install()`` 需要的最小 payload 接口。"""

    def __init__(self, source: Path, manifest: dict, base_dir: str):
        self.source = Path(source)
        self.manifest = manifest
        self.base_dir = base_dir
        self.kind = "zip"
        self.skipped: list[str] = []
        self.name = str(manifest.get("name") or self.source.stem).strip()
        self.version = str(manifest.get("version") or "").strip()
        self.built_at = str(manifest.get("built_at") or "").strip()
        self.file_infos: list[ModFile] = []
        self.files: list[dict] = []
        self._manifest_files: list[ModFile] = []

    # -- 构造 ---------------------------------------------------------
    @classmethod
    def load(cls, source) -> tuple["ZipModPackage", ModInfo]:
        path = Path(str(source)).expanduser()
        if not path.is_file():
            raise ModPackageError(f"Mod 包不存在：{path}")
        if not zipfile.is_zipfile(path):
            raise ModPackageError(f"不是有效的 zip 文件：{path.name}")
        total = 0
        with zipfile.ZipFile(path) as zf:
            manifest, base_dir = _read_zip_manifest(zf)
            name = str(manifest.get("name") or path.stem).strip()
            version = str(manifest.get("version") or "").strip()
            if not version:
                raise ModPackageError("manifest.json 缺少 version 字段。")
            app_id = str(manifest.get("game_appid") or "").strip()
            if app_id and app_id != APP_ID:
                raise ModPackageError(
                    f"Mod 包属于其他游戏（AppID {app_id}，期望 {APP_ID}），已拒绝。")
            raw_files = manifest.get("files")
            if not isinstance(raw_files, list) or not raw_files:
                raise ModPackageError("manifest.json 中 files 列表为空。")
            if len(raw_files) > MAX_ZIP_FILES:
                raise ModPackageError(f"manifest.json 中文件过多（{len(raw_files)}）。")

            members = {_normalize_member(info.filename): info
                       for info in zf.infolist() if not info.is_dir()}
            by_base: dict[str, list[str]] = {}
            for member in members:
                by_base.setdefault(member.rsplit("/", 1)[-1], []).append(member)

            file_infos: list[ModFile] = []
            seen: set[str] = set()
            for item in raw_files:
                if not isinstance(item, dict):
                    raise ModPackageError(f"manifest.json 文件条目格式无效：{item!r}")
                target_name = _safe_data_name(item.get("path"))
                lowered = target_name.lower()
                if lowered in seen:
                    raise ModPackageError(f"manifest.json 中文件重复：{target_name}")
                seen.add(lowered)

                digest = str(item.get("sha256") or "").strip().lower()
                if not _HEX64_RE.match(digest):
                    raise ModPackageError(f"{target_name} 的 sha256 无效。")
                try:
                    size = int(item.get("size") or 0)
                except (TypeError, ValueError) as exc:
                    raise ModPackageError(f"{target_name} 的 size 无效。") from exc
                if size < 0:
                    raise ModPackageError(f"{target_name} 的 size 无效。")

                member = _resolve_member(members, by_base, base_dir, target_name)
                info = members[member]
                if size and info.file_size != size:
                    raise ModPackageError(
                        f"{target_name} 大小与 manifest 不符"
                        f"（zip {info.file_size} / manifest {size}）。")
                total += info.file_size
                if total > MAX_TOTAL_UNCOMPRESSED:
                    raise ModPackageError("Mod 包解压后过大，已拒绝。")
                file_infos.append(ModFile(target_name, digest, size or info.file_size))

        package = cls(path, manifest, base_dir)
        package.file_infos = file_infos
        package.files = [{"name": item.path, "sha256": item.sha256}
                         for item in file_infos]
        package._manifest_files = list(file_infos)
        info = ModInfo(
            key=f"zip:{path.resolve()}",
            name=package.name,
            version=package.version,
            files=file_infos,
            source="zip",
            path=path.resolve(),
            built_at=package.built_at,
            description=str(manifest.get("description") or "").strip(),
            payload=package,
        )
        return package, info

    # -- payload 接口 --------------------------------------------------
    def extract_to(self, dest, on_file=None) -> list[dict]:
        dest = Path(dest)
        dest.mkdir(parents=True, exist_ok=True)
        results: list[dict] = []
        with zipfile.ZipFile(self.source) as zf:
            members = {_normalize_member(info.filename): info
                       for info in zf.infolist() if not info.is_dir()}
            by_base: dict[str, list[str]] = {}
            for member in members:
                by_base.setdefault(member.rsplit("/", 1)[-1], []).append(member)

            for item in self._manifest_files:
                member = _resolve_member(members, by_base, self.base_dir, item.path)
                target = dest / item.path
                tmp = target.with_name(target.name + ".part")
                digest = hashlib.sha256()
                with zf.open(members[member]) as src, open(tmp, "wb") as dst:
                    while True:
                        block = src.read(1024 * 1024)
                        if not block:
                            break
                        digest.update(block)
                        dst.write(block)
                if digest.hexdigest() != item.sha256.lower():
                    try:
                        tmp.unlink()
                    except OSError:
                        pass
                    raise core.PayloadError(
                        f"{item.path} 校验失败，Mod 包可能已损坏。")
                os.replace(tmp, target)
                results.append({"name": item.path, "sha256": item.sha256})
                if on_file is not None:
                    on_file(item.path)
        return results


def _resolve_member(members: dict[str, zipfile.ZipInfo], by_base: dict[str, list[str]],
                    base_dir: str, target_name: str) -> str:
    candidates = []
    for prefix in ((base_dir + "/") if base_dir else "", ""):
        candidate = prefix + target_name
        if candidate in members:
            candidates.append(candidate)
    if not candidates:
        candidates = by_base.get(target_name, [])
    if not candidates:
        raise ModPackageError(f"Mod 包中缺少文件：{target_name}")
    unique = sorted(set(candidates))
    if len(unique) > 1:
        raise ModPackageError(f"Mod 包中存在重名文件，无法确定使用哪个：{target_name}")
    return unique[0]


def load_zip_mod(source, strict: bool = True) -> ModInfo:
    try:
        _package, info = ZipModPackage.load(source)
        return info
    except ModPackageError as exc:
        if strict:
            raise
        return ModInfo(
            key=f"zip:{Path(source).resolve()}",
            name=Path(source).stem,
            version="?",
            source="zip",
            path=Path(source).resolve(),
            error=str(exc),
        )


def make_mod_zip(path, name: str, version: str, files: dict[str, bytes],
                 description: str = "") -> Path:
    """测试 / 工具用：生成一个合法的 Mod 包。"""
    entries = {}
    for filename, blob in files.items():
        entries[filename] = (blob, hashlib.sha256(blob).hexdigest(), len(blob))
    manifest = {
        "name": name,
        "version": version,
        "game_appid": APP_ID,
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "description": description,
        "files": [
            {"path": filename, "sha256": digest, "size": size}
            for filename, (_blob, digest, size) in entries.items()
        ],
    }
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json",
                    json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
        for filename, (blob, _digest, _size) in entries.items():
            zf.writestr(filename, blob)
    return target


# --------------------------------------------------------------------------
# Mod 目录扫描 / 已安装匹配
# --------------------------------------------------------------------------

def catalog_dirs() -> list[Path]:
    dirs = [managed_mods_dir()]
    portable = portable_mods_dir()
    if portable is not None:
        dirs.append(portable)
    unique: list[Path] = []
    seen: set[str] = set()
    for folder in dirs:
        key = str(folder.resolve()).lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(folder)
    return unique


def scan_mods(builtin: ModInfo | None, record: dict | None = None) -> list[ModInfo]:
    mods: list[ModInfo] = []
    if builtin is not None:
        mods.append(builtin)

    managed = managed_mods_dir().resolve()
    seen_paths: set[str] = set()
    for folder in catalog_dirs():
        try:
            candidates = sorted(folder.glob("*.zip"), key=lambda p: p.name.lower())
        except OSError:
            continue
        for path in candidates:
            try:
                key = str(path.resolve()).lower()
            except OSError:
                continue
            if key in seen_paths:
                continue
            seen_paths.add(key)
            info = load_zip_mod(path, strict=False)
            try:
                info.imported = path.resolve().parent == managed
            except OSError:
                info.imported = False
            mods.append(info)

    if isinstance(record, dict) and record.get("files"):
        rec_sig = _record_signature(record)
        if not any(mod.signature() == rec_sig for mod in mods if mod.valid):
            mods.insert(1 if builtin is not None else 0, _ghost_from_record(record))
    return mods


def _record_signature(record: dict) -> set[tuple[str, str]]:
    signature = set()
    for entry in record.get("files") or []:
        if not isinstance(entry, dict):
            continue
        path = str(entry.get("path") or "").lower()
        digest = str(entry.get("sha256_after") or "").lower()
        if path:
            signature.add((path, digest))
    return signature


def _ghost_from_record(record: dict) -> ModInfo:
    files = []
    for entry in record.get("files") or []:
        if isinstance(entry, dict):
            files.append(ModFile(str(entry.get("path") or ""),
                                 str(entry.get("sha256_after") or "")))
    return ModInfo(
        key=INSTALLED_GHOST_KEY,
        name=str(record.get("name") or "已安装的 Mod"),
        version=str(record.get("version") or "?"),
        files=files,
        source="record",
        description="该 Mod 来自安装记录，原始 Mod 包已不在 Mod 目录中。可停用并恢复原版。",
    )


def installed_key(mods: list[ModInfo], state: GameState) -> str | None:
    if not state.installed or not isinstance(state.record, dict):
        return None
    signature = _record_signature(state.record)
    for mod in mods:
        if mod.valid and mod.signature() == signature:
            return mod.key
    for mod in mods:
        if mod.key == INSTALLED_GHOST_KEY:
            return mod.key
    return None


# --------------------------------------------------------------------------
# 安装 / 卸载 / 校验
# --------------------------------------------------------------------------

def _install_backup_slot_free(game: Path) -> bool:
    root = game / DATA_DIR / BACKUP_ROOT_NAME
    return not (root / time.strftime("%Y%m%d-%H%M%S")).exists()


def install_mod(game_dir, mod: ModInfo, log=None, progress=None,
                replace: bool = False) -> dict:
    game = core.validate_game_dir(game_dir)
    if not mod.valid or mod.payload is None:
        raise core.InstallerError(f"Mod 包不可用：{mod.error or '缺少安装数据'}")

    def _log(message: str) -> None:
        if log is not None:
            log(message)

    if core.is_installed(game):
        if not replace:
            raise core.InstallerError("已有启用的 Mod，请先停用后再安装。")
        _log("正在停用当前 Mod 并恢复原版 ...")
        core.uninstall(game, log=log, progress=progress, keep_backup=True)

    # install_core 的备份目录按秒命名；切换 Mod 时可能刚好落在同一秒，
    # 这里等到下一秒，避免两个备份混进同一个目录。
    for _ in range(3):
        if _install_backup_slot_free(game):
            break
        _log("等待备份目录时间戳 …")
        time.sleep(0.35)

    _log(f"开始安装 {mod.name} v{mod.version} ...")
    summary = core.install(game, mod.payload, log=log, progress=progress)
    summary["name"] = mod.name
    summary["mod_key"] = mod.key
    return summary


def uninstall_mod(game_dir, log=None, progress=None,
                  keep_backup: bool = True, force: bool = False) -> dict:
    return core.uninstall(game_dir, log=log, progress=progress,
                          keep_backup=keep_backup, force=force)


def verify_install(game_dir) -> dict:
    """校验当前已安装 Mod 的文件 SHA256。"""
    game = core.validate_game_dir(game_dir)
    record = core.read_install_record(game)
    if not isinstance(record, dict):
        return {"installed": False, "ok": True, "files": [],
                "summary": "当前未启用 Mod。"}
    data_dir = game / DATA_DIR
    checks = []
    ok = True
    for entry in record.get("files") or []:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("path") or "")
        expected = str(entry.get("sha256_after") or "").lower()
        target = data_dir / name
        if not target.is_file():
            checks.append({"path": name, "ok": False, "detail": "文件缺失"})
            ok = False
            continue
        actual = sha256_file(target)
        good = bool(expected) and actual == expected
        checks.append({"path": name, "ok": good,
                       "detail": "SHA256 一致" if good else
                       f"SHA256 不一致（{actual[:12]}…）"})
        ok = ok and good
    summary = ("文件完整" if ok else "发现文件缺失或损坏，建议停用后重新安装")
    return {"installed": True, "ok": ok, "files": checks, "summary": summary,
            "name": record.get("name"), "version": record.get("version")}


def verify_mod_package(mod: ModInfo) -> dict:
    """校验 Mod 包内文件的 SHA256（不解压到游戏目录）。"""
    if not mod.valid or mod.payload is None:
        return {"ok": False, "summary": mod.error or "Mod 包不可用", "files": []}
    try:
        with tempfile.TemporaryDirectory(prefix="wavetale_mm_verify_") as tmp:
            mod.payload.extract_to(tmp)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "summary": str(exc), "files": []}
    return {"ok": True, "summary": f"{mod.file_count} 个文件校验通过", "files": []}


# --------------------------------------------------------------------------
# 备份
# --------------------------------------------------------------------------

@dataclass
class BackupInfo:
    path: Path
    name: str
    created_at: str = ""
    file_count: int = 0
    total_size: int = 0
    files: list[dict] = field(default_factory=list)
    error: str = ""
    is_active: bool = False
    kind: str = "install"

    @property
    def time_label(self) -> str:
        text = friendly_time(self.created_at)
        if text:
            return text
        try:
            return time.strftime("%Y-%m-%d %H:%M:%S",
                                 time.localtime(self.path.stat().st_mtime))
        except OSError:
            return self.name


_size_cache: dict[str, tuple[float, int]] = {}


def _dir_size(path: Path) -> int:
    key = str(path)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return 0
    cached = _size_cache.get(key)
    if cached and cached[0] == mtime:
        return cached[1]
    total = 0
    try:
        for child in path.rglob("*"):
            if child.is_file():
                try:
                    total += child.stat().st_size
                except OSError:
                    pass
    except OSError:
        return 0
    _size_cache[key] = (mtime, total)
    return total


def backup_root(game_dir) -> Path:
    return Path(str(game_dir)) / DATA_DIR / BACKUP_ROOT_NAME


def _active_backup_path(record: dict | None) -> Path | None:
    if not isinstance(record, dict):
        return None
    raw = str(record.get("backup_dir") or "").strip()
    if not raw:
        return None
    try:
        return Path(raw).resolve()
    except OSError:
        return None


def list_backups(game_dir, record: dict | None = None) -> list[BackupInfo]:
    root = backup_root(game_dir)
    if not root.is_dir():
        return []
    active = _active_backup_path(record)
    items: list[BackupInfo] = []
    try:
        children = [child for child in root.iterdir() if child.is_dir()]
    except OSError:
        return []
    for child in children:
        info = BackupInfo(path=child, name=child.name)
        manifest_path = child / BACKUP_MANIFEST_NAME
        try:
            info.is_active = bool(active) and child.resolve() == active
        except OSError:
            info.is_active = False
        if not manifest_path.is_file():
            info.error = "缺少 backup_manifest.json"
            info.kind = "orphan"
        else:
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError) as exc:
                info.error = f"清单读取失败：{exc}"
                manifest = None
            if isinstance(manifest, dict):
                info.created_at = str(manifest.get("created_at") or "")
                files = [item for item in (manifest.get("files") or [])
                         if isinstance(item, dict)]
                info.files = files
                info.file_count = len(files)
                info.kind = str(manifest.get("kind") or "install")
                info.total_size = _dir_size(child)
            elif manifest is not None:
                info.error = "清单格式无效"
        if not info.created_at:
            try:
                info.created_at = time.strftime(
                    "%Y-%m-%dT%H:%M:%S", time.localtime(child.stat().st_mtime))
            except OSError:
                pass
        items.append(info)
    items.sort(key=lambda item: (item.time_label, item.name), reverse=True)
    return items


def _validated_backup_dir(game_dir, backup: BackupInfo) -> Path:
    root = backup_root(game_dir).resolve()
    path = Path(backup.path).resolve()
    try:
        if os.path.commonpath([str(path), str(root)]) != str(root):
            raise core.InstallerError("备份目录不在游戏备份根目录中，已拒绝操作。")
    except ValueError as exc:
        raise core.InstallerError("备份目录无效，已拒绝操作。") from exc
    if path == root:
        raise core.InstallerError("不能直接操作备份根目录。")
    if not path.is_dir():
        raise core.InstallerError(f"备份目录不存在：{path}")
    return path


def _read_backup_manifest(backup_dir: Path) -> dict:
    path = backup_dir / BACKUP_MANIFEST_NAME
    try:
        manifest = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise core.InstallerError(f"备份清单读取失败：{exc}") from exc
    if not isinstance(manifest, dict):
        raise core.InstallerError("备份清单格式无效。")
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        raise core.InstallerError("备份清单中没有文件列表。")
    return manifest


def _unique_backup_dir(root: Path, suffix: str = "safety") -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    candidate = root / f"{stamp}-{suffix}"
    index = 1
    while candidate.exists():
        index += 1
        candidate = root / f"{stamp}-{suffix}-{index}"
    candidate.mkdir(parents=True, exist_ok=True)
    return candidate


def restore_backup(game_dir, backup: BackupInfo, log=None, progress=None,
                   safety: bool = True) -> dict:
    """把某个备份快照恢复到游戏目录（恢复前会再做一份安全备份）。"""
    game = core.validate_game_dir(game_dir)
    data_dir = game / DATA_DIR
    backup_dir = _validated_backup_dir(game, backup)
    manifest = _read_backup_manifest(backup_dir)
    entries = [item for item in (manifest.get("files") or []) if isinstance(item, dict)]
    if not entries:
        raise core.InstallerError("备份清单中没有可恢复的文件。")

    def _log(message: str) -> None:
        if log is not None:
            log(message)

    reporter = core._Progress(progress, len(entries) + 3)

    # ---- 预检：所有需要恢复的备份文件必须存在且校验通过 ----------------
    _log(f"检查备份：{backup_dir}")
    plan: list[dict] = []
    for entry in entries:
        name = core._safe_basename(entry.get("path") or "")
        existed = bool(entry.get("existed"))
        expected = str(entry.get("sha256_before") or "").lower()
        source = backup_dir / name
        if existed:
            if not source.is_file():
                raise core.InstallerError(
                    f"备份文件缺失：{name}\n可尝试在 Steam 中验证游戏文件完整性。")
            actual = sha256_file(source)
            if expected and actual != expected:
                raise core.InstallerError(
                    f"备份文件 {name} 校验失败，已中止恢复。")
        plan.append({"name": name, "existed": existed, "source": source,
                     "expected": expected})
        reporter.tick(f"检查 {name}")
    _log("备份校验通过。")

    # ---- 安全快照：恢复前保存当前文件 ---------------------------------
    safety_dir: Path | None = None
    if safety:
        safety_dir = _unique_backup_dir(backup_root(game))
        safety_files = []
        for item in plan:
            target = data_dir / item["name"]
            if target.is_file():
                shutil.copy2(target, safety_dir / item["name"])
                safety_files.append({
                    "path": item["name"],
                    "existed": True,
                    "sha256_before": sha256_file(target),
                })
            else:
                safety_files.append({
                    "path": item["name"], "existed": False, "sha256_before": None,
                })
        _write_backup_manifest(safety_dir, game, safety_files, kind="safety")
        _log(f"已创建安全备份：{safety_dir}")
        reporter.tick("创建安全备份")
    else:
        reporter.tick("跳过安全备份")

    # ---- 恢复 ---------------------------------------------------------
    record = core.read_install_record(game)
    record_paths = set()
    if isinstance(record, dict):
        for entry in record.get("files") or []:
            if isinstance(entry, dict):
                record_paths.add(str(entry.get("path") or "").lower())

    restored: list[str] = []
    removed: list[str] = []
    for item in plan:
        name = item["name"]
        target = data_dir / name
        if item["existed"]:
            tmp = data_dir / f".{name}.restore_tmp"
            shutil.copy2(item["source"], tmp)
            if item["expected"] and sha256_file(tmp) != item["expected"]:
                tmp.unlink(missing_ok=True)
                raise core.InstallerError(f"恢复 {name} 时校验失败。")
            os.replace(tmp, target)
            restored.append(name)
            _log(f"  已恢复 {name}")
        else:
            if name.lower() in record_paths and target.exists():
                target.unlink()
                removed.append(name)
                _log(f"  已删除 Mod 新增的 {name}")
            elif target.exists():
                _log(f"  [提示] {name} 不在安装记录中，保留现有文件")
        reporter.tick(f"恢复 {name}" if item["existed"] else f"处理 {name}")

    # 清理临时文件
    try:
        for leftover in data_dir.glob(".*.restore_tmp"):
            leftover.unlink(missing_ok=True)
    except OSError:
        pass

    if isinstance(record, dict):
        try:
            core.install_record_path(game).unlink(missing_ok=True)
            _log("已删除安装记录（游戏文件已回到备份快照状态）。")
        except OSError:
            pass

    reporter.finish()
    _log("备份恢复完成。")
    return {"restored": restored, "removed": removed,
            "backup_dir": str(backup_dir), "safety_dir": str(safety_dir) if safety else None}


def _write_backup_manifest(folder: Path, game: Path, files: list[dict],
                           kind: str = "install") -> None:
    payload = {
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "game_dir": str(game),
        "kind": kind,
        "files": files,
    }
    tmp = folder / (BACKUP_MANIFEST_NAME + ".writing")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    os.replace(tmp, folder / BACKUP_MANIFEST_NAME)


def delete_backup(game_dir, backup: BackupInfo, record: dict | None = None) -> None:
    backup_dir = _validated_backup_dir(game_dir, backup)
    if backup.is_active or _active_backup_path(record) == backup_dir:
        raise core.InstallerError(
            "这是当前启用 Mod 正在使用的备份，不能删除。\n请先停用 Mod，或先创建新的备份。")
    shutil.rmtree(backup_dir)


# --------------------------------------------------------------------------
# 启动 / 打开目录
# --------------------------------------------------------------------------

def parse_launch_args(text: str) -> list[str]:
    text = str(text or "").strip()
    if not text:
        return []
    try:
        parts = shlex.split(text, posix=False)
    except ValueError:
        parts = text.split()
    cleaned = []
    for part in parts:
        part = part.strip()
        if len(part) >= 2 and part[0] == part[-1] and part[0] in ("'", '"'):
            part = part[1:-1]
        if part:
            cleaned.append(part)
    return cleaned


def launch_game(game_dir, extra_args: str = "") -> subprocess.Popen:
    game = core.validate_game_dir(game_dir)
    exe = game / GAME_EXE
    args = [str(exe)] + parse_launch_args(extra_args)
    return subprocess.Popen(args, cwd=str(game), close_fds=True)


def open_path(path) -> None:
    target = Path(str(path))
    if not target.exists():
        raise core.InstallerError(f"路径不存在：{target}")
    if sys.platform == "win32":
        os.startfile(str(target))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(target)])


def open_url(url: str) -> None:
    """用系统默认浏览器打开链接（失败时退回 os.startfile / xdg-open）。"""
    target = str(url)
    try:
        if webbrowser.open(target):
            return
    except Exception:  # noqa: BLE001 - 浏览器注册表异常时继续尝试系统打开
        pass
    if sys.platform == "win32":
        os.startfile(target)  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", target])


def open_dev_guide() -> None:
    open_url(DEV_GUIDE_URL)


def open_game_dir(game_dir) -> None:
    game = core.validate_game_dir(game_dir)
    open_path(game)


def open_mods_dir() -> None:
    open_path(managed_mods_dir())


# --------------------------------------------------------------------------
# Mod 包导入
# --------------------------------------------------------------------------

def _safe_file_stem(name: str) -> str:
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return stem or "mod"


def import_mod_zip(source, log=None) -> ModInfo:
    """校验并复制一个外部 .zip 到管理器 Mod 目录。"""
    src = Path(str(source)).expanduser()
    info = load_zip_mod(src, strict=True)
    target_dir = managed_mods_dir()
    stem = _safe_file_stem(src.stem)
    target = target_dir / f"{stem}.zip"
    index = 1
    while target.exists():
        try:
            if target.resolve() == src.resolve():
                break
        except OSError:
            pass
        # 同一个包重复导入时直接复用，不产生 -1、-2 副本
        try:
            if (target.stat().st_size == src.stat().st_size
                    and sha256_file(target) == sha256_file(src)):
                break
        except OSError:
            pass
        target = target_dir / f"{stem}-{index}.zip"
        index += 1
    if not target.exists():
        shutil.copy2(src, target)
        if log is not None:
            log(f"已导入 Mod 包：{target}")
    info.path = target.resolve()
    info.key = f"zip:{info.path}"
    info.imported = True
    # 重新加载，确保 key/path 指向导入后的副本
    return load_zip_mod(target, strict=True)


def delete_mod_package(mod: ModInfo) -> None:
    if mod.source != "zip" or mod.path is None:
        raise core.InstallerError("只能删除外部 Mod 包。")
    path = Path(mod.path).resolve()
    managed = managed_mods_dir().resolve()
    try:
        if os.path.commonpath([str(path), str(managed)]) != str(managed):
            raise core.InstallerError("只能删除管理器 Mod 目录中的 Mod 包。")
    except ValueError as exc:
        raise core.InstallerError("Mod 包路径无效。") from exc
    if path.suffix.lower() != ".zip":
        raise core.InstallerError("只能删除 .zip Mod 包。")
    path.unlink(missing_ok=True)


# --------------------------------------------------------------------------
# 汇总（供 UI / 截图使用）
# --------------------------------------------------------------------------

@dataclass
class Dashboard:
    game: GameState
    payload_ready: bool
    payload_error: str
    builtin: ModInfo | None
    mods: list[ModInfo]
    active_key: str | None
    backups: list[BackupInfo]


def load_dashboard(game_dir="", payload_path=None) -> Dashboard:
    payload_ready = False
    payload_error = ""
    builtin: ModInfo | None = None
    source = resolve_payload(payload_path)
    if source is None:
        payload_error = "未找到内置汉化数据包（payload.zip）"
    else:
        try:
            builtin = load_builtin_mod(source)
            payload_ready = True
        except Exception as exc:  # noqa: BLE001
            payload_error = str(exc)

    state = get_game_state(game_dir)
    record = state.record if state.installed else None
    mods = scan_mods(builtin, record)
    active = installed_key(mods, state)
    backups = list_backups(game_dir, record) if state.valid else []
    return Dashboard(game=state, payload_ready=payload_ready,
                     payload_error=payload_error, builtin=builtin,
                     mods=mods, active_key=active, backups=backups)
