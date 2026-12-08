#!/usr/bin/env python3
"""Build the Wavetale Simplified-Chinese localisation mod files.

Usage::

    python tools/build_mod.py \\
        --game "D:\\Program Files (x86)\\Steam\\steamapps\\common\\Wavetale" \\
        --data "D:\\Workspace\\Wavetale_chs\\data" \\
        --out  "D:\\Workspace\\Wavetale_chs\\dist\\gamefiles"

Inputs (from --data):
    zhHans/localization.csv          -> TextAsset "Localization"
    zhHans/achievements.csv          -> TextAsset "Achievements"
    zhHans/dialog/<SCENE>_zhHans.yarn -> TextAsset "<SCENE>_zhHans"

Outputs (--out):
    resources.assets, globalgamemanagers, level3
    sharedassets0.assets             (only merged when already present in --out)
    ../manifest.json

The build is staged in a temporary directory, verified by re-loading every
output, and only then copied into --out with per-file atomic replacement.
On any failure nothing is written to --out.

``--fixture`` builds from generated placeholder Chinese (no data/zhHans
required).  It exists purely to exercise/verify the patch pipeline and never
writes into data/zhHans.

If another process is installing/restoring the live game while you build (the
smoke test does this), point ``--game`` at a pristine ``Wavetale_Data`` copy
instead of the Steam install.  The build fails fast if its inputs already
contain ``*_zhHans`` assets, so a half-installed game can never be patched
twice.
"""

from __future__ import annotations

import argparse
import copy
import csv
import datetime as _dt
import io
import json
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

import unity_common as uc  # noqa: E402


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


def log(message: str) -> None:
    print(message, flush=True)


def read_text(path: Path) -> str:
    """Read UTF-8 text, strip a possible BOM, keep CR/LF untouched."""
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig")
    return text


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def parse_csv_rows(text: str) -> List[List[str]]:
    rows = list(csv.reader(io.StringIO(text, newline="")))
    while rows and not any(cell.strip() for cell in rows[-1]):
        rows.pop()
    if not rows or not rows[0]:
        raise uc.UnityCommonError("CSV 为空或表头缺失")
    rows[0][0] = rows[0][0].lstrip("\ufeff")
    return rows


def serialize_csv(rows: Sequence[Sequence[str]]) -> str:
    """Serialize exactly like the original game CSV.

    The game's files keep the KEY column unquoted and quote every value column
    (``KEY,"value","value"``).  Preserve that shape to stay on the safest path
    for the in-game parser.
    """
    lines: List[str] = []
    for index, row in enumerate(rows):
        cells = list(row)
        if not cells:
            lines.append("")
            continue
        if index == 0:
            # The shipped header is unquoted: KEY,enUS,esES,...
            lines.append(",".join(str(cell).replace("\r", "").replace("\n", "") for cell in cells))
            continue
        escaped = [cells[0].replace('"', '""')]
        for cell in cells[1:]:
            escaped.append('"' + str(cell).replace('"', '""') + '"')
        lines.append(",".join(escaped))
    return "\r\n".join(lines) + "\r\n"


def _ensure_row_width(rows: List[List[str]], width: int) -> None:
    for row in rows:
        if len(row) < width:
            row.extend([""] * (width - len(row)))


def ensure_language_csv(text: str, add_lang_zh: bool, warnings: List[str], label: str) -> Tuple[str, List[List[str]]]:
    """Guarantee a ``zhTW`` output column (source producer uses ``zhHans``).

    The game's dialogue lookup only reads the last four characters of a script
    name, so the actual locale slot we ship is ``zhTW`` (enum 16).  Translation
    data is still authored as ``zhHans``; this function renames the column on
    the fly.

    Returns ``(serialized_text, rows)``.
    """
    original = text
    rows = parse_csv_rows(text)
    header = rows[0]
    if not header or header[0] != "KEY":
        raise uc.UnityCommonError(f"{label} 表头第一列必须是 KEY，实际为 {header[:2]!r}")

    changed = False
    if "zhTW" not in header:
        if "zhHans" in header:
            header[header.index("zhHans")] = "zhTW"
            changed = True
            warnings.append(f"{label}: 已将 zhHans 列重命名为 zhTW（游戏对话使用 4 字符槽）")
        else:
            header.append("zhTW")
            _ensure_row_width(rows, len(header))
            changed = True
            warnings.append(f"{label}: 缺少 zhTW 列，已追加（内容为空，需翻译数据）")

    zh_index = header.index("zhTW")
    _ensure_row_width(rows, len(header))

    if add_lang_zh:
        existing = None
        for row in rows[1:]:
            if row and row[0] == "LANG_ZH":
                existing = row
                break
        if existing is None:
            row = [""] * len(header)
            row[0] = "LANG_ZH"
            row[zh_index] = "简体中文"
            rows.append(row)
            changed = True
            warnings.append(f"{label}: 缺少 LANG_ZH 行，已追加")
        elif not existing[zh_index].strip():
            existing[zh_index] = "简体中文"
            changed = True
            warnings.append(f"{label}: LANG_ZH 的 zhTW 值为空，已填入“简体中文”")

    # Warn about obviously untranslated data but do not fail the build.
    empty = sum(1 for row in rows[1:] if len(row) > zh_index and not row[zh_index].strip())
    if empty:
        warnings.append(f"{label}: zhTW 列有 {empty}/{len(rows) - 1} 行为空")

    if changed:
        return serialize_csv(rows), rows
    # Contract already satisfied: keep the producer's exact bytes.
    return original.lstrip("\ufeff"), rows


# ---------------------------------------------------------------------------
# Yarn parsing / normalisation
# ---------------------------------------------------------------------------


@dataclass
class YarnEntry:
    key: str
    text: str


def parse_yarn(text: str) -> List[YarnEntry]:
    """Parse the game's Yarn TextAsset format.

    Each logical entry starts with U+00A7 (or the legacy ``\\x00\\x00`` from
    older docs); ``KEY`` and text are separated by ``@``.  Physical line
    breaks inside a dialogue line (seen in MISC/PLAZA English data) are folded
    into the text with ``\\n``.
    """
    entries: List[YarnEntry] = []
    normalised = text.replace("\r\n", "\n").replace("\r", "\n")
    for line in normalised.split("\n"):
        if line.startswith(uc.YARN_PREFIX):
            body = line[1:]
            key, sep, value = body.partition("@")
            if not sep:
                raise uc.UnityCommonError(f"Yarn 行缺少 @ 分隔符：{line[:80]!r}")
            entries.append(YarnEntry(key, value))
        elif line.startswith(uc.LEGACY_YARN_PREFIX):
            body = line[2:]
            key, sep, value = body.partition("@")
            if not sep:
                raise uc.UnityCommonError(f"Yarn 行缺少 @ 分隔符：{line[:80]!r}")
            entries.append(YarnEntry(key, value))
        elif line.strip() == "":
            continue
        else:
            if not entries:
                raise uc.UnityCommonError(f"Yarn 文件首行不是 §KEY@text：{line[:80]!r}")
            entries[-1].text += "\n" + line
    return entries


def serialize_yarn(entries: Sequence[YarnEntry]) -> str:
    """Serialize to the exact format used by the shipped game assets."""
    lines = []
    for entry in entries:
        text = entry.text.replace("\r\n", "\n").replace("\r", "\n")
        text = text.replace("\n", "\r\n")
        lines.append(f"{uc.YARN_PREFIX}{entry.key}@{text}")
    return "\r\n".join(lines) + "\r\n"


def normalise_yarn(zh_text: str, sample_text: str, scene: str, warnings: List[str]) -> str:
    """Validate zhHans entries against the game's enUS keys and normalise."""
    sample = parse_yarn(sample_text)
    entries = parse_yarn(zh_text)
    sample_keys = [entry.key for entry in sample]
    keys = [entry.key for entry in entries]

    if len(keys) != len(sample_keys):
        raise uc.UnityCommonError(
            f"{scene}: Yarn 条目数不一致（zhHans={len(keys)}，enUS={len(sample_keys)}）"
        )
    if keys != sample_keys:
        for index, (got, expected) in enumerate(zip(keys, sample_keys)):
            if got != expected:
                raise uc.UnityCommonError(
                    f"{scene}: 第 {index + 1} 个 KEY 不匹配（zhHans={got!r}，期望={expected!r}）"
                )
        raise uc.UnityCommonError(f"{scene}: KEY 顺序与 enUS 不一致")

    empty = sum(1 for entry in entries if not entry.text.strip())
    if empty:
        warnings.append(f"{scene}: {empty}/{len(entries)} 条对话译文为空（游戏会显示空白）")
    return serialize_yarn(entries)


# ---------------------------------------------------------------------------
# build data (real or fixture)
# ---------------------------------------------------------------------------


@dataclass
class BuildData:
    localization_csv: str
    achievements_csv: str
    yarn: Dict[str, str]
    source: str
    warnings: List[str] = field(default_factory=list)
    localization_rows: List[List[str]] = field(default_factory=list)
    achievements_rows: List[List[str]] = field(default_factory=list)


def load_data_dir(data_dir: Path) -> BuildData:
    zh_dir = data_dir / "zhHans"
    loc_path = zh_dir / "localization.csv"
    ach_path = zh_dir / "achievements.csv"
    missing = [str(p) for p in (loc_path, ach_path) if not p.is_file()]
    if missing:
        raise uc.UnityCommonError(
            "缺少翻译数据：" + "、".join(missing) + "。请先运行翻译子任务，或使用 --fixture 自测。"
        )

    warnings: List[str] = []
    loc_text, loc_rows = ensure_language_csv(read_text(loc_path), True, warnings, "Localization")
    ach_text, ach_rows = ensure_language_csv(read_text(ach_path), False, warnings, "Achievements")

    yarn: Dict[str, str] = {}
    for scene in uc.DIALOG_SCENES:
        path = zh_dir / "dialog" / f"{scene}_zhHans.yarn"
        if not path.is_file():
            raise uc.UnityCommonError(f"缺少对话翻译：{path}")
        yarn[scene] = read_text(path)

    return BuildData(
        localization_csv=loc_text,
        achievements_csv=ach_text,
        yarn=yarn,
        source="data",
        warnings=warnings,
        localization_rows=loc_rows,
        achievements_rows=ach_rows,
    )


def _fixture_csv(original_text: str, add_lang_zh: bool, warnings: List[str], label: str) -> Tuple[str, List[List[str]]]:
    rows = parse_csv_rows(original_text)
    header = rows[0]
    if "zhHans" in header:
        index = header.index("zhHans")
        header.pop(index)
        for row in rows[1:]:
            if index < len(row):
                row.pop(index)
    header.append("zhTW")
    _ensure_row_width(rows, len(header))
    zh_index = header.index("zhTW")
    en_index = header.index("enUS") if "enUS" in header else 1

    for row in rows[1:]:
        value = row[en_index].strip()
        if row[0].startswith("LANG_"):
            row[zh_index] = "简体中文" if row[0] == "LANG_ZH" else ("【中文】" + value if value else "")
        else:
            row[zh_index] = "【测试】" + value if value else "【测试】"

    if add_lang_zh and not any(row[0] == "LANG_ZH" for row in rows[1:]):
        row = [""] * len(header)
        row[0] = "LANG_ZH"
        row[zh_index] = "简体中文"
        rows.append(row)
        warnings.append(f"{label}: fixture 追加 LANG_ZH 行")

    return serialize_csv(rows), rows


def build_fixture_data(game: Path, game_data: Path) -> BuildData:
    """Generate a complete placeholder Chinese data set from the game assets."""
    env = uc.load_assets(game_data / "resources.assets")
    text_assets = uc.text_assets_by_name(env)
    warnings: List[str] = ["fixture 数据：仅用于测试补丁管线，不是真实翻译"]

    def script(name: str) -> str:
        if name not in text_assets:
            raise uc.UnityCommonError(f"fixture: resources.assets 中找不到 TextAsset {name}")
        return uc.get_text_asset_script(text_assets[name])

    loc_text, loc_rows = _fixture_csv(script("Localization"), True, warnings, "Localization")
    ach_text, ach_rows = _fixture_csv(script("Achievements"), False, warnings, "Achievements")

    yarn: Dict[str, str] = {}
    for scene in uc.DIALOG_SCENES:
        entries = parse_yarn(script(f"{scene}_enUS"))
        for entry in entries:
            entry.text = "【测试】" + entry.text if entry.text.strip() else "【测试对话】"
        yarn[scene] = serialize_yarn(entries)
    uc.close_environment(env)

    return BuildData(
        localization_csv=loc_text,
        achievements_csv=ach_text,
        yarn=yarn,
        source="fixture",
        warnings=warnings,
        localization_rows=loc_rows,
        achievements_rows=ach_rows,
    )


def materialise_fixture(data: BuildData, fixture_dir: Path) -> None:
    """Write fixture inputs so the real file-reading path is exercised too."""
    write_text(fixture_dir / "zhHans" / "localization.csv", data.localization_csv)
    write_text(fixture_dir / "zhHans" / "achievements.csv", data.achievements_csv)
    for scene, text in data.yarn.items():
        write_text(fixture_dir / "zhHans" / "dialog" / f"{scene}_zhHans.yarn", text)


# ---------------------------------------------------------------------------
# builder
# ---------------------------------------------------------------------------


class ModBuilder:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.game_data = uc.game_data_dir(args.game)
        self.out_dir = Path(args.out).resolve()
        self.manifest_path = (
            Path(args.manifest).resolve()
            if args.manifest
            else self.out_dir.parent / "manifest.json"
        )
        self.stage_dir = Path(tempfile.mkdtemp(prefix="wavetale_chs_build_"))
        self.warnings: List[str] = []
        self.script_map: Dict[int, str] = {}
        self.renames: Dict[str, Dict[str, object]] = {}
        self.baseline_yarn_keys: Dict[str, List[str]] = {}
        self.baseline_language_keys: List[dict] = []
        self.baseline_platform: Dict[int, Dict[str, object]] = {}
        self.platform_output: Optional[Path] = None
        self.platform_changes: List[dict] = []
        self.verify_lines: List[str] = []
        self.created_files: List[Path] = []

    # -- entry point --------------------------------------------------------

    def run(self) -> int:
        try:
            self._run()
            return 0
        except Exception:
            # Never leave half-written files in --out: only _install() writes
            # there, and it is called after full verification.
            raise
        finally:
            shutil.rmtree(self.stage_dir, ignore_errors=True)

    def _run(self) -> None:
        log(f"[1/7] 游戏数据目录: {self.game_data}")
        self.script_map = uc.load_script_map(self.game_data)
        log(f"       MonoScript: {len(self.script_map)}")

        data = self._load_data()
        self.warnings.extend(data.warnings)
        log(f"[2/7] 翻译数据源: {data.source}")

        self._capture_baselines()
        log("[3/7] 生成 resources.assets ...")
        self._build_resources(data)
        log("[4/7] 生成 globalgamemanagers ...")
        self._build_globalgamemanagers()
        log("[5/7] 生成 level3 ...")
        self._build_level3()
        log("[6/7] 平台语言（sharedassets0.assets）...")
        self._build_platform()

        log("[7/7] 重新加载校验 ...")
        self._verify_stage(data)

        self._install(data)
        self._write_manifest(data)
        self._print_summary(data)
        if data.source == "fixture":
            log("注意：本次是 --fixture 测试构建，输出不可用于正式发布。")

    # -- data ---------------------------------------------------------------

    def _load_data(self) -> BuildData:
        if self.args.fixture:
            data = build_fixture_data(Path(self.args.game), self.game_data)
            if self.args.fixture_dir:
                fixture_dir = Path(self.args.fixture_dir).resolve()
                materialise_fixture(data, fixture_dir)
                log(f"       fixture 输入已写入 {fixture_dir}")
                data = load_data_dir(fixture_dir)
                data.source = "fixture"
            return data
        return load_data_dir(Path(self.args.data).resolve())

    # -- baselines ----------------------------------------------------------

    def _capture_baselines(self) -> None:
        env = uc.load_assets(self.game_data / "resources.assets")
        assets = uc.text_assets_by_name(env)
        for scene in uc.DIALOG_SCENES:
            name = f"{scene}_enUS"
            if name not in assets:
                raise uc.UnityCommonError(f"resources.assets 缺少基准对话 {name}")
            self.baseline_yarn_keys[scene] = [entry.key for entry in parse_yarn(uc.get_text_asset_script(assets[name]))]

        env3 = uc.load_assets(self.game_data / "level3")
        obj, data, _tree = self._find_language_page(env3)
        self.baseline_language_keys = copy.deepcopy(data.get("languageKeys") or [])
        if not self.baseline_language_keys:
            raise uc.UnityCommonError("level3: LanguagePage.languageKeys 为空，无法作为基准")

        env_platform = None
        if not self.args.no_platform:
            env_platform = uc.load_assets(self._platform_source())
            self.baseline_platform = uc.read_platform_languages(env_platform, self.script_map)
            if not self.baseline_platform:
                raise uc.UnityCommonError("sharedassets0.assets 中找不到 GamePlatformSettings")
            uc.close_environment(env_platform)
        uc.close_environment(env3)
        uc.close_environment(env)

    # -- resources.assets ---------------------------------------------------

    def _build_resources(self, data: BuildData) -> None:
        env = uc.load_assets(self.game_data / "resources.assets")
        assets = uc.text_assets_by_name(env)

        if "Localization" not in assets:
            raise uc.UnityCommonError("resources.assets 缺少 TextAsset Localization")
        if "Achievements" not in assets:
            raise uc.UnityCommonError("resources.assets 缺少 TextAsset Achievements")

        uc.set_text_asset(assets["Localization"], script=data.localization_csv)
        uc.set_text_asset(assets["Achievements"], script=data.achievements_csv)

        for scene in uc.DIALOG_SCENES:
            if scene not in data.yarn:
                raise uc.UnityCommonError(f"翻译数据缺少场景 {scene} 的 Yarn")
            stub_name = next(
                (f"{scene}_{code}" for code in uc.STUB_LANGUAGE_CODES if f"{scene}_{code}" in assets),
                None,
            )
            if stub_name is None:
                raise uc.UnityCommonError(
                    f"resources.assets 中找不到可复用的 {scene}_plPL（或 csCZ/huHU/nlNL/skSK）TextAsset"
                )
            stub_code = stub_name.split("_", 1)[1]
            new_name = f"{scene}_zhTW"
            if new_name in assets:
                raise uc.UnityCommonError(f"resources.assets 已存在 {new_name}，拒绝覆盖")
            sample = uc.get_text_asset_script(assets[f"{scene}_enUS"])
            yarn_text = normalise_yarn(data.yarn[scene], sample, scene, self.warnings)
            obj = assets[stub_name]
            uc.set_text_asset(obj, name=new_name, script=yarn_text)
            self.renames[scene] = {
                "path_id": int(obj.path_id),
                "stub_code": stub_code,
                "stub_asset": stub_name,
                "asset": new_name,
            }
            log(f"      {stub_name} -> {new_name} ({len(data.yarn[scene])} chars)")

        written = uc.save_serialized_file(env, self.stage_dir)
        self.created_files.append(written)
        uc.close_environment(env)

        # Immediate sanity check that the saved file can be parsed again.
        reloaded = uc.reload_assets(written)
        names = uc.text_assets_by_name(reloaded)
        for scene, info in self.renames.items():
            if info["asset"] not in names:
                raise uc.UnityCommonError(f"保存后 resources.assets 缺少 {info['asset']}")
        uc.close_environment(reloaded)

    # -- globalgamemanagers -------------------------------------------------

    def _build_globalgamemanagers(self) -> None:
        env = uc.load_assets(self.game_data / "globalgamemanagers")
        managers = [obj for obj in env.objects if obj.type.name == "ResourceManager"]
        if not managers:
            raise uc.UnityCommonError("globalgamemanagers 中找不到 ResourceManager")
        container = managers[0].read()

        entries = list(container.m_Container)
        new_entries = []
        changed = 0
        for key, pptr in entries:
            replaced = key
            for scene, info in self.renames.items():
                old_key = f"dialogscripts/{scene.lower()}_{info['stub_code'].lower()}"
                if key.lower() == old_key:
                    replaced = f"dialogscripts/{scene.lower()}_zhtw"
                    break
            if replaced != key:
                changed += 1
            new_entries.append((replaced, pptr))

        if changed != len(self.renames):
            missing = len(self.renames) - changed
            raise uc.UnityCommonError(
                f"ResourceManager 只找到 {changed}/{len(self.renames)} 个待替换的 dialogscripts key"
            )

        # Make sure no stale *_zhtw duplicate exists before appending.
        keys_lower = {key.lower() for key, _ in new_entries}
        for scene, info in self.renames.items():
            new_key = f"dialogscripts/{scene.lower()}_zhtw"
            if new_key.lower() not in keys_lower:
                raise uc.UnityCommonError(f"替换后缺少 ResourceManager key：{new_key}")

        container.m_Container = new_entries
        container.save()
        written = uc.save_serialized_file(env, self.stage_dir)
        uc.close_environment(env)
        self.created_files.append(written)
        log(f"      ResourceManager: {len(entries)} 项，重命名 {changed} 个 dialogscripts key")

    # -- level3 -------------------------------------------------------------

    def _find_language_page(self, env):
        tree = uc.make_typetree("Assembly-CSharp.dll", "LanguagePage")
        candidates = uc.find_monobehaviours(env, self.script_map, "LanguagePage")
        if not candidates:
            raise uc.UnityCommonError("level3 中找不到 LanguagePage MonoBehaviour")
        for obj in candidates:
            try:
                data = uc.read_monobehaviour_typetree(obj, tree)
            except uc.UnityCommonError:
                continue
            if data.get("languageKeys"):
                return obj, data, tree
        raise uc.UnityCommonError("level3 中无法解析 LanguagePage.languageKeys")

    def _patch_language_menu(self, env) -> None:
        """Repurpose the Danish text-language menu item as 简体中文.

        The language page is a static list of 13 ``MenuSelection`` objects; it
        does not enumerate the CSV header.  We keep all other 12 languages and
        turn the Danish slot into Chinese (internal locale ``zhTW``, enum 16).
        """
        tree = uc.make_typetree("Assembly-CSharp.dll", "MenuSelection")
        patched = 0
        for obj in uc.find_monobehaviours(env, self.script_map, "MenuSelection"):
            try:
                data = uc.read_monobehaviour_typetree(obj, tree)
            except uc.UnityCommonError:
                continue
            if int(data.get("_itemAction", -1)) != 22 or int(data.get("language", -1)) != 23:
                continue
            data["language"] = uc.CHINESE_SLOT
            uc.write_monobehaviour_typetree(obj, data, tree)
            label_pid = int((data.get("label") or {}).get("m_PathID") or 0)
            if label_pid:
                label_obj = next((o for o in env.objects if int(o.path_id) == label_pid), None)
                if label_obj is not None:
                    raw = label_obj.get_raw_data()
                    for old in (b"Dansk", b"Danish", b"DANSK"):
                        if raw.count(old) == 1:
                            new = ("简" + " " * (len(old) - 3)).encode("utf-8")
                            if len(new) == len(old):
                                label_obj.set_raw_data(raw.replace(old, new, 1))
                                log(f"      language menu label: {old.decode()} -> {new.decode()}")
                            break
            patched += 1
        if patched:
            log(f"      TextPage 语言菜单: 已将 {patched} 个 Danish 项改为中文 (language=16)")
        else:
            self.warnings.append("level3: 未找到 Danish 语言菜单项，中文可能无法在菜单中选择")

    def _build_level3(self) -> None:
        env = uc.load_assets(self.game_data / "level3")
        obj, data, tree = self._find_language_page(env)
        keys = list(data.get("languageKeys") or [])
        if not keys:
            raise uc.UnityCommonError("LanguagePage.languageKeys 为空")

        if any(int(item.get("language", -1)) == uc.CHINESE_SLOT for item in keys) or any(
            item.get("localizationKey") == "LANG_ZH" for item in keys
        ):
            log("      LanguagePage 已包含中文项，跳过追加")
        else:
            keys.append({"language": uc.CHINESE_SLOT, "localizationKey": "LANG_ZH"})
            data["languageKeys"] = keys
            uc.write_monobehaviour_typetree(obj, data, tree)
            log(f"      LanguagePage(pathID={obj.path_id}): languageKeys {len(keys) - 1} -> {len(keys)}")

        self._patch_language_menu(env)

        written = uc.save_serialized_file(env, self.stage_dir)
        uc.close_environment(env)
        self.created_files.append(written)

    def _patch_dialog_script_paths(self, env) -> None:
        """Point the 10 repurposed ``*_plPL`` dialogue paths at ``*_zhTW``.

        ``DialogSettings.scriptPaths`` is a 180-entry string[] in
        ``sharedassets0.assets`` (pathID 7904).  Its generated typetree is not
        reliable because of nested generic collections, so patch the raw
        serialized string bytes instead.  ``plPL`` and ``zhTW`` are both four
        characters, so no offsets or length prefixes change.
        """
        patched = 0
        found = 0
        for obj in uc.find_monobehaviours(env, self.script_map, "DialogSettings"):
            raw = obj.get_raw_data()
            if not raw:
                continue
            found += 1
            count = raw.count(b"_plPL")
            if count:
                raw = raw.replace(b"_plPL", f"_{uc.CHINESE_LANG_CODE}".encode("ascii"))
                obj.set_raw_data(raw)
                patched += count
            # Also normalise a previously patched zhHans build if present.
            count2 = raw.count(b"_zhHans")
            if count2:
                raw = raw.replace(b"_zhHans", f"_{uc.CHINESE_LANG_CODE}".encode("ascii"))
                obj.set_raw_data(raw)
                patched += count2

        if found:
            log(f"      DialogSettings.scriptPaths: 已替换 {patched} 个语言后缀（{found} 个对象）")
        else:
            self.warnings.append("sharedassets0: 未找到 DialogSettings.scriptPaths，对话可能无法加载")
        return patched

    def _patch_default_settings(self, env) -> int:
        """Make fresh profiles start in Chinese (text language slot 16)."""
        tree = uc.make_typetree("Assembly-CSharp.dll", "DefaultSettingsAsset")
        patched = 0
        for obj in uc.find_monobehaviours(env, self.script_map, "DefaultSettingsAsset"):
            try:
                data = uc.read_monobehaviour_typetree(obj, tree)
            except uc.UnityCommonError:
                continue
            settings = data.get("_generalSettings") or {}
            if int(settings.get("textLanguage", -1)) == uc.CHINESE_SLOT:
                continue
            settings["textLanguage"] = uc.CHINESE_SLOT
            data["_generalSettings"] = settings
            uc.write_monobehaviour_typetree(obj, data, tree)
            patched += 1
        if patched:
            log(f"      DefaultSettings: 新存档默认文本语言 -> {uc.CHINESE_SLOT} (中文)")
        return patched

    # -- sharedassets0 platform languages -----------------------------------

    def _platform_source(self) -> Path:
        if self.args.platform_src:
            return Path(self.args.platform_src).resolve()
        output = self._platform_output_path()
        out_platform = self.out_dir / "sharedassets0.assets"
        if output is not None and output == out_platform and output.is_file():
            # Merge with the font sub-task's already patched file so font
            # changes are preserved.  (A stale internal pending copy is never
            # used as a source; it is always rebuilt from the game files.)
            return output
        return self.game_data / "sharedassets0.assets"

    def _platform_output_path(self) -> Optional[Path]:
        if self.args.no_platform:
            return None
        if self.args.platform_out:
            return Path(self.args.platform_out).resolve()
        out_platform = self.out_dir / "sharedassets0.assets"
        if out_platform.is_file():
            return out_platform
        # Font sub-task owns dist/gamefiles/sharedassets0.assets.  When it has
        # not produced its file yet, keep the language patch aside instead of
        # creating/overwriting that file.
        return (
            REPO_ROOT
            / ".build"
            / "patcher_test"
            / "platform"
            / "sharedassets0.assets"
        )

    def _build_platform(self) -> None:
        output = self._platform_output_path()
        if output is None:
            log("      已通过 --no-platform 跳过")
            self.platform_output = None
            return

        source = self._platform_source()
        log(f"      源: {source}")
        env = uc.load_assets(source)
        changes = uc.patch_platform_languages(env, self.script_map)
        self.platform_changes = changes
        dialog_changes = self._patch_dialog_script_paths(env)
        default_changes = self._patch_default_settings(env)
        stage_file = self.stage_dir / "sharedassets0.assets"
        if changes or dialog_changes or default_changes:
            uc.save_serialized_file(env, self.stage_dir)
        else:
            # UnityPy does not write a file that has no dirty objects; a plain
            # copy is both correct and byte-identical to the input.
            shutil.copy2(source, stage_file)
        if not stage_file.is_file():
            raise uc.UnityCommonError(f"平台补丁输出缺失：{stage_file}")
        uc.close_environment(env)
        self.platform_output = output
        self._platform_stage_file = stage_file
        if not changes:
            log("      所有 GamePlatformSettings 已包含中文槽位(16)")
        else:
            for change in changes:
                log(f"      {change['name'] or change['path_id']}: supportedLanguages -> {change['languages']}")
        if output != self.out_dir / "sharedassets0.assets":
            log(f"      注意：字体子任务尚未产出 sharedassets0.assets，补丁暂存于 {output}")

    # -- verification -------------------------------------------------------

    def _verify_stage(self, data: BuildData) -> None:
        lines: List[str] = []

        # resources.assets --------------------------------------------------
        res_path = self.stage_dir / "resources.assets"
        env = uc.reload_assets(res_path)
        assets = uc.text_assets_by_name(env)

        loc_rows = parse_csv_rows(uc.get_text_asset_script(assets["Localization"]))
        header = loc_rows[0]
        if "zhTW" not in header:
            raise uc.UnityCommonError("校验失败：Localization 缺少 zhTW 列")
        if not any(row[0] == "LANG_ZH" for row in loc_rows[1:]):
            raise uc.UnityCommonError("校验失败：Localization 缺少 LANG_ZH 行")
        lines.append(f"Localization: {len(header)} 列（含 zhTW），{len(loc_rows) - 1} 行，LANG_ZH 存在")

        ach_rows = parse_csv_rows(uc.get_text_asset_script(assets["Achievements"]))
        if "zhTW" not in ach_rows[0]:
            raise uc.UnityCommonError("校验失败：Achievements 缺少 zhTW 列")
        lines.append(f"Achievements: {len(ach_rows[0])} 列（含 zhTW），{len(ach_rows) - 1} 行")

        lines.append("Yarn TextAsset（10 场景）：")
        for scene in uc.DIALOG_SCENES:
            info = self.renames[scene]
            name = str(info["asset"])
            if name not in assets:
                raise uc.UnityCommonError(f"校验失败：resources.assets 缺少 {name}")
            if info["stub_asset"] in assets:
                raise uc.UnityCommonError(f"校验失败：旧 TextAsset {info['stub_asset']} 仍然存在")
            entries = parse_yarn(uc.get_text_asset_script(assets[name]))
            keys = [entry.key for entry in entries]
            expected = self.baseline_yarn_keys[scene]
            if keys != expected:
                raise uc.UnityCommonError(
                    f"校验失败：{name} 的 KEY 与 enUS 不一致（{len(keys)} vs {len(expected)}）"
                )
            empty = sum(1 for entry in entries if not entry.text.strip())
            lines.append(f"  {name}: {len(entries)} 行，KEY 全部匹配，空文本 {empty}")
        uc.close_environment(env)

        # globalgamemanagers ------------------------------------------------
        ggm_path = self.stage_dir / "globalgamemanagers"
        env = uc.reload_assets(ggm_path)
        container = [obj for obj in env.objects if obj.type.name == "ResourceManager"][0].read()
        by_key = {key.lower(): pptr for key, pptr in container.m_Container}
        lines.append(f"ResourceManager: {len(by_key)} 个 container key")
        for scene, info in self.renames.items():
            old_key = f"dialogscripts/{scene.lower()}_{str(info['stub_code']).lower()}"
            new_key = f"dialogscripts/{scene.lower()}_zhtw"
            if new_key not in by_key:
                raise uc.UnityCommonError(f"校验失败：ResourceManager 缺少 {new_key}")
            if old_key in by_key:
                raise uc.UnityCommonError(f"校验失败：ResourceManager 仍含旧 key {old_key}")
            if int(by_key[new_key].m_PathID) != int(info["path_id"]):
                raise uc.UnityCommonError(f"校验失败：{new_key} 的 PPtr 被意外修改")
            lines.append(f"  {new_key} -> pathID {by_key[new_key].m_PathID}")
        uc.close_environment(env)

        # level3 ------------------------------------------------------------
        level_path = self.stage_dir / "level3"
        env = uc.load_assets(level_path)
        obj, level_data, _tree = self._find_language_page(env)
        keys = list(level_data.get("languageKeys") or [])
        zh_items = [item for item in keys if int(item.get("language", -1)) == uc.CHINESE_SLOT]
        if len(keys) != len(self.baseline_language_keys) + 1:
            raise uc.UnityCommonError(
                f"校验失败：LanguagePage.languageKeys 应为 {len(self.baseline_language_keys) + 1} 项，实际 {len(keys)}"
            )
        if len(zh_items) != 1 or zh_items[0].get("localizationKey") != "LANG_ZH":
            raise uc.UnityCommonError("校验失败：LanguagePage 中文项不正确")
        if keys[: len(self.baseline_language_keys)] != self.baseline_language_keys:
            raise uc.UnityCommonError("校验失败：LanguagePage 原有 languageKeys 被修改")
        lines.append(
            f"LanguagePage: {len(keys)} 项，末项 {keys[-1]}，原有 {len(self.baseline_language_keys)} 项保持不变"
        )

        menu_tree = uc.make_typetree("Assembly-CSharp.dll", "MenuSelection")
        menu_langs = []
        for mobj in uc.find_monobehaviours(env, self.script_map, "MenuSelection"):
            try:
                mdata = uc.read_monobehaviour_typetree(mobj, menu_tree)
            except uc.UnityCommonError:
                continue
            if int(mdata.get("_itemAction", -1)) == 22:
                menu_langs.append(int(mdata.get("language", -1)))
        if uc.CHINESE_SLOT not in menu_langs:
            raise uc.UnityCommonError("校验失败：TextPage 语言菜单中没有中文选项(16)")
        lines.append(f"TextPage 语言菜单: {len(menu_langs)} 项，中文槽位 16 存在")
        uc.close_environment(env)

        # platform ----------------------------------------------------------
        if self.platform_output is not None:
            platform_path = self._platform_stage_file
            penv = uc.reload_assets(platform_path)
            plats = uc.read_platform_languages(penv, self.script_map)
            if not plats:
                raise uc.UnityCommonError("校验失败：sharedassets0.assets 中没有 GamePlatformSettings")
            for path_id, info in plats.items():
                if uc.CHINESE_SLOT not in info["languages"]:
                    raise uc.UnityCommonError(
                        f"校验失败：{info['name'] or path_id} supportedLanguages 缺少 16"
                    )
                baseline = self.baseline_platform.get(path_id, {"languages": []})["languages"]
                if [x for x in baseline if x != uc.CHINESE_SLOT] != [
                    x for x in info["languages"] if x != uc.CHINESE_SLOT
                ]:
                    raise uc.UnityCommonError(
                        f"校验失败：{info['name'] or path_id} 原有 supportedLanguages 被修改"
                    )
                lines.append(
                    f"  {info['name'] or path_id}: {baseline} -> {info['languages']}"
                )

            ds_paths = []
            for ds_obj in uc.find_monobehaviours(penv, self.script_map, "DialogSettings"):
                raw = ds_obj.get_raw_data() or b""
                ds_paths.append(raw)
            if ds_paths:
                missing = []
                for s in uc.DIALOG_SCENES:
                    needle = f"DialogScripts/{s}_{uc.CHINESE_LANG_CODE}".encode("ascii")
                    if not any(needle in raw for raw in ds_paths):
                        missing.append(f"DialogScripts/{s}_{uc.CHINESE_LANG_CODE}")
                if missing:
                    raise uc.UnityCommonError(f"校验失败：DialogSettings.scriptPaths 缺少 {missing}")
                lines.append("DialogSettings.scriptPaths: 10 个中文对话路径存在")
            else:
                raise uc.UnityCommonError("校验失败：sharedassets0 中没有 DialogSettings")

            dst = uc.make_typetree("Assembly-CSharp.dll", "DefaultSettingsAsset")
            default_ok = False
            for ds_obj in uc.find_monobehaviours(penv, self.script_map, "DefaultSettingsAsset"):
                try:
                    ds_data = uc.read_monobehaviour_typetree(ds_obj, dst)
                except uc.UnityCommonError:
                    continue
                if int((ds_data.get("_generalSettings") or {}).get("textLanguage", -1)) == uc.CHINESE_SLOT:
                    default_ok = True
            if not default_ok:
                raise uc.UnityCommonError("校验失败：DefaultSettings.textLanguage 不是中文槽位 16")
            lines.append("DefaultSettings: 新存档默认文本语言 = 16 (中文)")
            uc.close_environment(penv)
        else:
            lines.append("平台语言: 已跳过")

        self.verify_lines = lines
        for line in lines:
            log("      " + line)

    # -- install / manifest -------------------------------------------------

    def _install(self, data: BuildData) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        targets: List[Tuple[Path, Path]] = []
        for name in ("resources.assets", "globalgamemanagers", "level3"):
            targets.append((self.stage_dir / name, self.out_dir / name))

        if self.platform_output is not None:
            targets.append((self._platform_stage_file, self.platform_output))

        # Install with per-file atomic replace; keep a backup of any existing
        # destination so a failure can restore the previous state.
        completed: List[Tuple[Path, Optional[Path]]] = []
        try:
            for src, dst in targets:
                if not src.is_file():
                    raise uc.UnityCommonError(f"缺少待安装文件：{src}")
                dst.parent.mkdir(parents=True, exist_ok=True)
                tmp = dst.with_name(dst.name + ".install_tmp")
                shutil.copy2(src, tmp)

                backup: Optional[Path] = None
                if dst.exists():
                    backup = dst.with_name(dst.name + ".install_bak")
                    if backup.exists():
                        backup.unlink()
                    os.replace(dst, backup)

                os.replace(tmp, dst)
                completed.append((dst, backup))
                if dst.parent == self.out_dir:
                    log(f"      写入 {dst} ({dst.stat().st_size} bytes)")
        except Exception:
            # Roll back everything installed in this run.
            for dst, backup in reversed(completed):
                try:
                    if backup is not None and backup.exists():
                        os.replace(backup, dst)
                    elif dst.exists():
                        dst.unlink()
                except OSError:
                    pass
            for src, dst in targets:
                for suffix in (".install_tmp", ".install_bak"):
                    stray = dst.with_name(dst.name + suffix)
                    if stray.exists():
                        try:
                            stray.unlink()
                        except OSError:
                            pass
            raise

        # Success: drop the backups.
        for _dst, backup in completed:
            if backup is not None and backup.exists():
                try:
                    backup.unlink()
                except OSError:
                    pass

    def _write_manifest(self, data: BuildData) -> None:
        files = []
        for path in sorted(self.out_dir.iterdir()):
            if not path.is_file():
                continue
            if path.name == self.manifest_path.name and path.parent == self.manifest_path.parent:
                continue
            files.append(
                {
                    "path": path.name,
                    "size": path.stat().st_size,
                    "sha256": uc.sha256_file(path),
                }
            )

        manifest = {
            "name": "Wavetale 简体中文汉化",
            "version": self.args.version,
            "built_at": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "game_appid": str(self.args.appid),
            "files": files,
        }
        if data.source == "fixture":
            manifest["fixture"] = True
        if self.platform_output is not None and self.platform_output.parent != self.out_dir:
            manifest["pending"] = {
                "sharedassets0.assets": {
                    "path": str(self.platform_output),
                    "sha256": uc.sha256_file(self.platform_output),
                    "note": "字体子任务产出 sharedassets0.assets 后，重新运行 build_mod 以合并平台语言补丁",
                }
            }

        self.manifest_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.manifest_path.with_name(self.manifest_path.name + ".tmp")
        tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.manifest_path)
        log(f"      manifest: {self.manifest_path}")

    # -- summary ------------------------------------------------------------

    def _print_summary(self, data: BuildData) -> None:
        log("")
        log("构建完成")
        log(f"  数据源: {data.source}")
        log(f"  输出目录: {self.out_dir}")
        for name in ("resources.assets", "globalgamemanagers", "level3"):
            path = self.out_dir / name
            log(f"  {name}: {path.stat().st_size} bytes  sha256={uc.sha256_file(path)}")
        if self.platform_output is not None:
            log(
                f"  sharedassets0.assets 平台补丁: {self.platform_output} "
                f"({self.platform_output.stat().st_size} bytes)"
            )
        if self.warnings:
            log("  警告:")
            for warning in self.warnings:
                log(f"    - {warning}")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Wavetale 简体中文汉化资产打包器",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--game", required=True, help="游戏根目录（含 Wavetale_Data）")
    parser.add_argument("--data", default=str(REPO_ROOT / "data"), help="翻译数据目录")
    parser.add_argument("--out", default=str(REPO_ROOT / "dist" / "gamefiles"), help="输出目录")
    parser.add_argument("--manifest", default=None, help="manifest.json 路径（默认 <out>/../manifest.json）")
    parser.add_argument("--version", default="1.0.0", help="manifest 版本号")
    parser.add_argument("--appid", default="1823930", help="Steam AppID")
    parser.add_argument("--fixture", action="store_true", help="使用内置占位中文数据自测（不读取 data/zhHans）")
    parser.add_argument("--fixture-dir", default=None, help="把 fixture 输入写到该目录并从该目录读取")
    parser.add_argument("--no-platform", action="store_true", help="跳过 sharedassets0.assets 平台语言补丁")
    parser.add_argument("--platform-out", default=None, help="sharedassets0.assets 补丁输出路径")
    parser.add_argument("--platform-src", default=None, help="sharedassets0.assets 输入路径（默认游戏原文件/已有补丁）")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - best effort only
            pass

    parser = build_parser()
    args = parser.parse_args(argv)
    builder = ModBuilder(args)
    try:
        return builder.run()
    except uc.UnityCommonError as exc:
        log(f"错误: {exc}")
        return 2
    except Exception as exc:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        log(f"未处理的错误: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
