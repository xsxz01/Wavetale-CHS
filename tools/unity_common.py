"""Shared UnityPy helpers for the Wavetale Chinese-localisation mod.

The game is Unity 2019.4.40f1 / IL2CPP.  IL2CPP MonoBehaviours have no
serialized TypeTree, so reading them requires a TypeTree generated from the
Il2CppDumper DummyDll assemblies (see docs/TECH_NOTES.md section 5).

This module is the single shared implementation used by
``tools/build_mod.py`` (and can be imported by other tooling):

* load / save SerializedFile (``.assets`` and extension-less files)
* generate MonoBehaviour TypeTree from ``.research/DummyDll``
* resolve a MonoBehaviour's script class without a TypeTree
* find / read / write MonoBehaviour objects
* patch ``GamePlatformSettings.supportedLanguages``

Nothing in this module writes to the game installation; every save is directed
to an explicit output path chosen by the caller.
"""

from __future__ import annotations

import glob
import hashlib
import os
import struct
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import UnityPy
from UnityPy.enums import ClassIDType
from UnityPy.helpers.TypeTreeGenerator import TypeTreeGenerator
from UnityPy.helpers.TypeTreeNode import TypeTreeNode

# ---------------------------------------------------------------------------
# constants
# ---------------------------------------------------------------------------

#: Unity version reported by the game (Wavetale_Data/globalgamemanagers).
UNITY_VERSION = "2019.4.40f1"

#: Alignment flag required after bool / byte fields when building a TypeTree.
#: Without it, serialized offsets drift and typetree reads/writes corrupt data.
ALIGN_META_FLAG = 0x4000

#: SystemLanguageDetailed.Chinese_Simplified (internal enum value; its code
#: string is ``zhHans`` and is **not usable for dialogue scripts** because the
#: game parses the last four characters of a script name).
CHINESE_SIMPLIFIED = 13

#: We use the built-in 4-character locale slot ``zhTW``
#: (SystemLanguageDetailed.Taiwanese = 16).  The UI will still be labelled
#: 简体中文; this slot only exists so dialogue script names such as
#: ``DANDELION_zhTW`` are parsed correctly by the game's
#: ``Substring(len - 4, 4)`` lookup.
CHINESE_SLOT = 16
CHINESE_LANG_CODE = "zhTW"

#: Scene names that have Yarn dialogue TextAssets in resources.assets.
DIALOG_SCENES: Tuple[str, ...] = (
    "CANDLEHILL",
    "DANDELION",
    "FLOWERING",
    "MISC",
    "NEEDLEPRICK",
    "NIGHTORCHARD",
    "PLAZA",
    "SLEEPY",
    "TEST",
    "TESTYARN",
)

#: Languages whose Yarn TextAssets in this build are empty stubs and can be
#: repurposed (renamed) for zhHans without adding new objects.
STUB_LANGUAGE_CODES: Tuple[str, ...] = ("plPL", "csCZ", "huHU", "nlNL", "skSK")

#: Prefix every Yarn dialogue line starts with in this game build.
#: NOTE: docs/TECH_NOTES.md says ``\x00\x00`` but the shipped assets actually
#: use U+00A7 (SECTION SIGN, UTF-8 ``C2 A7``).  The parser below accepts both
#: and always writes U+00A7.
YARN_PREFIX = "\u00a7"
LEGACY_YARN_PREFIX = "\x00\x00"


class UnityCommonError(RuntimeError):
    """Raised for all recoverable asset-pipeline errors."""


# ---------------------------------------------------------------------------
# generic helpers
# ---------------------------------------------------------------------------


def sha256_file(path: os.PathLike | str, chunk_size: int = 1024 * 1024) -> str:
    """Return the hex SHA-256 of *path*."""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def game_data_dir(game_dir: os.PathLike | str) -> Path:
    """Validate a game root (or ``Wavetale_Data``) and return ``Wavetale_Data``."""
    root = Path(game_dir).expanduser().resolve()
    candidates = [root, root / "Wavetale_Data"]
    for candidate in candidates:
        if (candidate / "resources.assets").is_file() and (
            candidate / "globalgamemanagers"
        ).is_file():
            return candidate
    raise UnityCommonError(
        f"不是有效的 Wavetale 安装目录（找不到 Wavetale_Data/resources.assets）：{root}"
    )


def _object_type_name(obj) -> str:
    try:
        return obj.type.name
    except Exception:  # pragma: no cover - very old UnityPy fallback
        return str(obj.type)


# ---------------------------------------------------------------------------
# SerializedFile loading / saving
# ---------------------------------------------------------------------------


def load_assets(path: os.PathLike | str):
    """Load a ``.assets`` file or an extension-less SerializedFile.

    Returns a ``UnityPy.environment.Environment``.
    """
    path = Path(path)
    if not path.is_file():
        raise UnityCommonError(f"资源文件不存在：{path}")
    try:
        env = UnityPy.load(str(path))
    except Exception as exc:  # noqa: BLE001 - surface a readable message
        raise UnityCommonError(f"UnityPy 无法读取 {path.name}：{exc}") from exc
    if not env.objects:
        raise UnityCommonError(f"{path.name} 中没有解析到任何对象")
    return env


#: Alias with a more explicit name for callers.
load_serialized_file = load_assets


def environment_file_name(env) -> str:
    """Best-effort original file name of a (single file) Environment."""
    for file_obj in env.files.values():
        name = getattr(file_obj, "name", None)
        if name:
            return Path(name).name
    raise UnityCommonError("无法确定 Environment 的原始文件名")


def save_serialized_file(env, out_dir: os.PathLike | str) -> Path:
    """Save *env* with ``pack='none'`` into *out_dir*.

    The original file name is preserved (important for ``globalgamemanagers``
    and ``level3`` which have no extension).  Returns the written path.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    name = environment_file_name(env)
    try:
        env.save(pack="none", out_path=str(out_dir))
    except Exception as exc:  # noqa: BLE001
        raise UnityCommonError(f"保存 {name} 失败：{exc}") from exc
    written = out_dir / name
    if not written.is_file():
        raise UnityCommonError(
            f"保存后找不到输出文件：{written}"
            "（UnityPy 只写出已修改的 SerializedFile；请确认调用前确实修改了对象）"
        )
    return written


def reload_assets(path: os.PathLike | str):
    """Re-open a saved file and make sure UnityPy can parse it again."""
    return load_assets(path)


def close_environment(env) -> None:
    """Release file handles held by a loaded Environment.

    UnityPy keeps the source file open through each SerializedFile reader.
    On Windows an open handle prevents renaming/replacing the file, which
    matters when a build merges into an existing output in place.  Call this
    after the last use of an Environment.
    """
    for file_obj in list(getattr(env, "files", {}).values()):
        reader = getattr(file_obj, "reader", None)
        if reader is None:
            continue
        try:
            reader.dispose()
        except Exception:  # noqa: BLE001 - best effort
            stream = getattr(reader, "stream", None)
            try:
                if stream is not None and not stream.closed:
                    stream.close()
            except Exception:  # noqa: BLE001
                pass


# ---------------------------------------------------------------------------
# TypeTree generation (IL2CPP MonoBehaviour support)
# ---------------------------------------------------------------------------

_generator_cache: Dict[Tuple[str, str], TypeTreeGenerator] = {}
_typetree_cache: Dict[Tuple[str, str, str], TypeTreeNode] = {}


def default_dummy_dll_dir() -> Path:
    """Return ``<repo>/.research/DummyDll``."""
    repo = Path(__file__).resolve().parent.parent
    return repo / ".research" / "DummyDll"


def get_typetree_generator(
    dll_dir: os.PathLike | str | None = None,
    unity_version: str = UNITY_VERSION,
):
    """Load (and cache) a TypeTreeGenerator over all DummyDll assemblies."""
    dll_dir = Path(dll_dir) if dll_dir else default_dummy_dll_dir()
    key = (str(dll_dir.resolve()), unity_version)
    if key in _generator_cache:
        return _generator_cache[key]

    dll_paths = sorted(glob.glob(str(dll_dir / "*.dll")))
    if not dll_paths:
        raise UnityCommonError(
            f"找不到 DummyDll：{dll_dir}（需要 Il2CppDumper 输出，见 docs/TECH_NOTES.md 第 5 节）"
        )

    generator = TypeTreeGenerator(unity_version)
    for dll_path in dll_paths:
        with open(dll_path, "rb") as fh:
            generator.load_dll(fh.read())
    _generator_cache[key] = generator
    return generator


def make_typetree(
    assembly: str,
    class_name: str,
    dll_dir: os.PathLike | str | None = None,
    unity_version: str = UNITY_VERSION,
) -> TypeTreeNode:
    """Build a UnityPy TypeTreeNode for *class_name* from the DummyDll.

    ``UInt8`` / ``SInt8`` / ``bool`` nodes get the 0x4000 alignment flag; this
    is mandatory, otherwise all following fields are misaligned.
    """
    dll_key = str(Path(dll_dir).resolve()) if dll_dir else str(default_dummy_dll_dir().resolve())
    key = (dll_key, unity_version, f"{assembly}::{class_name}")
    if key in _typetree_cache:
        return _typetree_cache[key]

    generator = get_typetree_generator(dll_dir, unity_version)
    try:
        nodes = generator.get_nodes(assembly, class_name)
    except Exception as exc:  # noqa: BLE001
        raise UnityCommonError(
            f"TypeTree 生成失败：{assembly} / {class_name}：{exc}"
        ) from exc
    if not nodes:
        raise UnityCommonError(f"TypeTree 为空：{assembly} / {class_name}")

    node_dicts = []
    for node in nodes:
        flag = getattr(node, "m_MetaFlag", 0) or 0
        if node.m_Type in ("UInt8", "SInt8", "bool"):
            flag |= ALIGN_META_FLAG
        node_dicts.append(
            {
                "m_Level": node.m_Level,
                "m_Type": node.m_Type,
                "m_Name": node.m_Name,
                "m_ByteSize": 0,
                "m_Version": 0,
                "m_Children": [],
                "m_MetaFlag": flag,
            }
        )
    tree = TypeTreeNode.from_list(node_dicts)
    _typetree_cache[key] = tree
    return tree


def read_monobehaviour_typetree(obj, tree: TypeTreeNode) -> dict:
    """Read an IL2CPP MonoBehaviour using a generated TypeTree."""
    try:
        return obj.read_typetree(tree)
    except Exception as exc:  # noqa: BLE001
        raise UnityCommonError(
            f"读取 MonoBehaviour(pathID={obj.path_id}) 失败：{exc}"
        ) from exc


def write_monobehaviour_typetree(obj, data: dict, tree: TypeTreeNode) -> None:
    """Write an IL2CPP MonoBehaviour using a generated TypeTree."""
    try:
        obj.save_typetree(data, tree)
    except Exception as exc:  # noqa: BLE001
        raise UnityCommonError(
            f"写入 MonoBehaviour(pathID={obj.path_id}) 失败：{exc}"
        ) from exc


# ---------------------------------------------------------------------------
# MonoBehaviour script resolution (no TypeTree needed)
# ---------------------------------------------------------------------------


def read_monobehaviour_script_id(obj) -> int:
    """Read ``m_Script.m_PathID`` from raw MonoBehaviour bytes.

    Layout (Unity 2019, little endian):
    ``m_GameObject`` PPtr (int32 fileID + int64 pathID = 12 bytes),
    ``m_Enabled`` (uint8, 4-byte aligned),
    ``m_Script`` PPtr at offset 16.
    """
    raw = obj.get_raw_data()
    if len(raw) < 28:
        return 0
    try:
        _file_id, _path_id, _enabled = struct.unpack_from("<iqB", raw, 0)
        _script_file, script_path = struct.unpack_from("<iq", raw, 16)
    except struct.error:
        return 0
    return int(script_path)


def load_script_map(data_dir: os.PathLike | str) -> Dict[int, str]:
    """Map MonoScript pathID -> class name using ``globalgamemanagers.assets``.

    The game stores all 2715 MonoScripts in ``globalgamemanagers.assets``.
    Returns ``{path_id: class_name}``.
    """
    path = Path(data_dir) / "globalgamemanagers.assets"
    if not path.is_file():
        raise UnityCommonError(f"缺少 MonoScript 表：{path}")
    env = load_assets(path)
    script_map: Dict[int, str] = {}
    for obj in env.objects:
        if _object_type_name(obj) != "MonoScript":
            continue
        try:
            script = obj.read()
        except Exception:  # noqa: BLE001 - skip unreadable entries
            continue
        class_name = getattr(script, "m_ClassName", None)
        if class_name:
            script_map[int(obj.path_id)] = class_name
    if not script_map:
        raise UnityCommonError(f"未能从 {path.name} 读取任何 MonoScript")
    close_environment(env)
    return script_map


def iter_monobehaviours(env) -> Iterable:
    for obj in env.objects:
        if obj.type == ClassIDType.MonoBehaviour:
            yield obj


def find_monobehaviours(
    env,
    script_map: Dict[int, str],
    class_name: Optional[str] = None,
) -> List:
    """Find MonoBehaviour objects by C# class name (from MonoScript pathID).

    Class matching works without a TypeTree: the script pathID is read from
    the raw MonoBehaviour header and resolved through ``script_map``.
    """
    found = []
    for obj in iter_monobehaviours(env):
        if class_name is not None:
            script_id = read_monobehaviour_script_id(obj)
            if script_map.get(script_id) != class_name:
                continue
        found.append(obj)
    return found


# ---------------------------------------------------------------------------
# Asset-level helpers
# ---------------------------------------------------------------------------


def text_assets_by_name(env) -> Dict[str, object]:
    """Return ``{m_Name: ObjectReader}`` for all TextAssets in *env*."""
    result: Dict[str, object] = {}
    for obj in env.objects:
        if obj.type != ClassIDType.TextAsset:
            continue
        try:
            data = obj.read()
        except Exception:  # noqa: BLE001
            continue
        result[data.m_Name] = obj
    return result


def get_text_asset_script(obj) -> str:
    data = obj.read()
    script = data.m_Script
    if isinstance(script, bytes):
        script = script.decode("utf-8", "surrogateescape")
    return script


def set_text_asset(obj, name: Optional[str] = None, script: Optional[str] = None) -> None:
    """Rename / rewrite a TextAsset and persist it into its Environment."""
    data = obj.read()
    if name is not None:
        data.m_Name = name
    if script is not None:
        data.m_Script = script
    data.save()


# ---------------------------------------------------------------------------
# GamePlatformSettings
# ---------------------------------------------------------------------------


def patch_platform_languages(
    env,
    script_map: Dict[int, str],
    target_language: int = CHINESE_SLOT,
) -> List[Dict[str, object]]:
    """Append *target_language* to every ``GamePlatformSettings`` asset.

    All platform setting assets (Default/Steam/PS4/PS5/Switch/Xbone/Stadia)
    share the ``GamePlatformSettings`` script (pathID 756) and the
    ``supportedLanguages`` array.  Existing entries are kept; duplicates are
    never added.

    Returns a list of change records (``path_id``, ``name``, ``languages``).
    ``name`` is ``None`` when it could not be read.
    """
    tree = make_typetree("Assembly-CSharp.dll", "GamePlatformSettings")
    changes: List[Dict[str, object]] = []
    for obj in find_monobehaviours(env, script_map, "GamePlatformSettings"):
        data = read_monobehaviour_typetree(obj, tree)
        languages = list(data.get("supportedLanguages") or [])
        if target_language in languages:
            continue
        languages.append(target_language)
        data["supportedLanguages"] = languages
        write_monobehaviour_typetree(obj, data, tree)
        changes.append(
            {
                "path_id": int(obj.path_id),
                "name": data.get("m_Name") or None,
                "languages": languages,
            }
        )
    return changes


def read_platform_languages(env, script_map: Dict[int, str]) -> Dict[int, Dict[str, object]]:
    """Read all ``GamePlatformSettings.supportedLanguages`` arrays."""
    tree = make_typetree("Assembly-CSharp.dll", "GamePlatformSettings")
    result: Dict[int, Dict[str, object]] = {}
    for obj in find_monobehaviours(env, script_map, "GamePlatformSettings"):
        data = read_monobehaviour_typetree(obj, tree)
        result[int(obj.path_id)] = {
            "name": data.get("m_Name") or None,
            "languages": list(data.get("supportedLanguages") or []),
        }
    return result


__all__ = [
    "ALIGN_META_FLAG",
    "CHINESE_SIMPLIFIED",
    "CHINESE_SLOT",
    "CHINESE_LANG_CODE",
    "DIALOG_SCENES",
    "LEGACY_YARN_PREFIX",
    "STUB_LANGUAGE_CODES",
    "UNITY_VERSION",
    "YARN_PREFIX",
    "UnityCommonError",
    "close_environment",
    "default_dummy_dll_dir",
    "environment_file_name",
    "find_monobehaviours",
    "game_data_dir",
    "get_text_asset_script",
    "get_typetree_generator",
    "iter_monobehaviours",
    "load_assets",
    "load_script_map",
    "load_serialized_file",
    "make_typetree",
    "patch_platform_languages",
    "read_platform_languages",
    "read_monobehaviour_script_id",
    "read_monobehaviour_typetree",
    "reload_assets",
    "save_serialized_file",
    "set_text_asset",
    "sha256_file",
    "text_assets_by_name",
    "write_monobehaviour_typetree",
]
