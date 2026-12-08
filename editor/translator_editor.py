#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Wavetale 简体中文翻译词条编辑器。

单文件 Tkinter 应用，仅依赖 Python 标准库。

用法：
    python editor/translator_editor.py
    python editor/translator_editor.py --data-dir D:\\path\\to\\data
    python editor/translator_editor.py --self-test

数据格式见 docs/DATA_SCHEMA.md。
"""

from __future__ import annotations

import argparse
import csv
import ctypes
import io
import json
import os
import re
import sys
import tempfile
import traceback
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

APP_TITLE = "Wavetale 简体中文翻译编辑器"
KINDS: tuple[str, ...] = ("ui", "achievement", "dialog")
STATUSES: tuple[str, ...] = ("machine", "edited", "reviewed", "todo")

KIND_LABELS: dict[str, str] = {
    "ui": "UI",
    "achievement": "成就",
    "dialog": "对话",
}
STATUS_LABELS: dict[str, str] = {
    "machine": "机翻",
    "edited": "已修改",
    "reviewed": "已校对",
    "todo": "待处理",
}
STATUS_ORDER: dict[str, int] = {name: i for i, name in enumerate(STATUSES)}

SAMPLE_FILE = "sample_translations.json"
ZH_COLUMN = "zhHans"
YARN_PREFIX = "\u00a7"  # 游戏 TextAsset 实际使用的对话行前缀
LEGACY_YARN_PREFIX = "\x00\x00"  # 旧文档中记录的前缀，仍需兼容


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------


class DataError(Exception):
    """数据文件结构错误、损坏或保存校验失败。"""


def script_dir() -> Path:
    return Path(__file__).resolve().parent


def project_root() -> Path:
    return script_dir().parent


@dataclass(frozen=True)
class EditorPaths:
    root: Path
    data_dir: Path
    translations: Path
    sample: Path
    export_dir: Path


def resolve_paths(data_dir: str | os.PathLike[str] | None = None) -> EditorPaths:
    root = project_root()
    if data_dir:
        data = Path(data_dir).expanduser().resolve()
    else:
        data = root / "data"
    return EditorPaths(
        root=root,
        data_dir=data,
        translations=data / "translations.json",
        sample=script_dir() / SAMPLE_FILE,
        export_dir=data / "zhHans",
    )


def atomic_write_text(path: str | os.PathLike[str], text: str) -> None:
    """先把内容写入同目录临时文件，再原子替换目标文件。"""

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return str(value)


# ---------------------------------------------------------------------------
# 文档加载 / 校验 / 保存
# ---------------------------------------------------------------------------


@dataclass
class Document:
    path: Path | None
    raw: dict[str, Any]
    entries: list[dict[str, Any]]
    warnings: list[str] = field(default_factory=list)
    sample: bool = False


@dataclass
class LoadResult:
    doc: Document
    mode: str  # "data" | "sample" | "corrupt"
    message: str = ""


def document_from_raw(raw: Any, path: Path | None = None) -> Document:
    if not isinstance(raw, dict):
        raise DataError("根节点必须是 JSON 对象（{...}）。")
    entries = raw.get("entries")
    if not isinstance(entries, list):
        raise DataError("缺少 entries 数组，或 entries 不是数组。")

    warnings: list[str] = []
    seen: dict[str, int] = {}
    for pos, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            raise DataError(f"entries 第 {pos} 项不是对象。")

        entry_id = entry.get("id")
        if not isinstance(entry_id, str) or not entry_id.strip():
            raise DataError(f"entries 第 {pos} 项缺少有效的 id。")
        if entry_id in seen:
            first = seen[entry_id]
            raise DataError(
                f"id 重复：{entry_id!r}（第 {first} 项与第 {pos} 项）。"
                "请先修复数据文件，编辑器不会覆盖原文件。"
            )
        seen[entry_id] = pos

        entry["id"] = entry_id
        entry["kind"] = _as_text(entry.get("kind") or "ui")
        if entry["kind"] not in KINDS:
            warnings.append(f"第 {pos} 项 kind={entry['kind']!r} 不在约定范围内。")
        for name in ("file", "key", "source", "machine", "manual", "note"):
            entry[name] = _as_text(entry.get(name, ""))

        status = _as_text(entry.get("status") or "")
        if status not in STATUSES:
            if status:
                warnings.append(
                    f"第 {pos} 项 status={status!r} 无效，已按翻译内容修正。"
                )
            status = "machine" if entry["machine"].strip() else "todo"
            entry["status"] = status

    return Document(path=path, raw=raw, entries=entries, warnings=warnings)


def load_document(path: str | os.PathLike[str]) -> Document:
    file_path = Path(path)
    try:
        with open(file_path, "r", encoding="utf-8-sig", newline="") as handle:
            text = handle.read()
    except FileNotFoundError:
        raise
    except UnicodeDecodeError as exc:
        raise DataError(f"文件不是有效的 UTF-8 编码：{exc}") from exc
    except OSError as exc:
        raise DataError(f"无法读取文件：{exc}") from exc

    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DataError(
            f"JSON 解析失败（第 {exc.lineno} 行，第 {exc.colno} 列）：{exc.msg}"
        ) from exc

    try:
        return document_from_raw(raw, file_path)
    except DataError as exc:
        raise DataError(f"{file_path.name}：{exc}") from exc


def open_document(translations_path: Path, sample_path: Path) -> LoadResult:
    """打开主数据；缺失时回退示例，损坏时保护原文件。"""

    if translations_path.exists():
        try:
            doc = load_document(translations_path)
            return LoadResult(doc=doc, mode="data")
        except DataError as exc:
            sample = load_document(sample_path)
            sample.path = None
            sample.sample = True
            return LoadResult(
                doc=sample,
                mode="corrupt",
                message=(
                    f"无法读取 {translations_path}：\n\n{exc}\n\n"
                    "已加载示例数据。为保护原文件，保存时将要求另存为。"
                ),
            )
        except OSError as exc:
            sample = load_document(sample_path)
            sample.path = None
            sample.sample = True
            return LoadResult(
                doc=sample,
                mode="corrupt",
                message=(
                    f"无法读取 {translations_path}：\n\n{exc}\n\n"
                    "已加载示例数据。为保护原文件，保存时将要求另存为。"
                ),
            )

    sample = load_document(sample_path)
    sample.path = None
    sample.sample = True
    return LoadResult(
        doc=sample,
        mode="sample",
        message=(
            f"未找到 {translations_path}，已自动加载示例数据：\n{sample_path}\n\n"
            "可先浏览、编辑和测试导出；保存时会询问是否写入 data/translations.json。"
        ),
    )


def validate_entries_for_save(entries: Sequence[Mapping[str, Any]]) -> None:
    seen: dict[str, int] = {}
    for pos, entry in enumerate(entries, start=1):
        if not isinstance(entry, Mapping):
            raise DataError(f"第 {pos} 条词目不是对象。")
        entry_id = _as_text(entry.get("id")).strip()
        if not entry_id:
            raise DataError(f"第 {pos} 条词目缺少 id，无法保存。")
        if entry_id in seen:
            raise DataError(
                f"id 不唯一：{entry_id!r}（第 {seen[entry_id]} 条与第 {pos} 条）。"
                "保存已中止，原文件未被修改。"
            )
        seen[entry_id] = pos


def save_document(
    doc: Document, target: str | os.PathLike[str] | None = None
) -> Path:
    target_path = Path(target) if target is not None else doc.path
    if target_path is None:
        raise DataError("没有保存路径。")
    validate_entries_for_save(doc.entries)
    doc.raw["entries"] = doc.entries
    try:
        payload = json.dumps(doc.raw, ensure_ascii=False, indent=2)
    except (TypeError, ValueError) as exc:
        raise DataError(f"无法序列化数据：{exc}") from exc
    atomic_write_text(target_path, payload + "\n")
    doc.path = target_path
    doc.sample = False
    return target_path


# ---------------------------------------------------------------------------
# 查询 / 排序 / 统计
# ---------------------------------------------------------------------------


def effective_text(entry: Mapping[str, Any], fallback_to_source: bool = True) -> str:
    """人工优先，其次机翻，最后原文。"""

    manual = _as_text(entry.get("manual"))
    if manual.strip():
        return manual
    machine = _as_text(entry.get("machine"))
    if machine.strip():
        return machine
    if fallback_to_source:
        return _as_text(entry.get("source"))
    return ""


def export_text(entry: Mapping[str, Any]) -> str:
    """导出规则：优先人工译文，其次机翻，最后回退原文。

    回退原文可避免尚未翻译的条目在游戏内变成空白
    （与 tools/translate.py 的导出行为保持一致）。
    """

    return effective_text(entry, fallback_to_source=True)


def is_fallback(entry: Mapping[str, Any]) -> bool:
    return not _as_text(entry.get("manual")).strip()


def entry_occurrence(entry: Mapping[str, Any]) -> int:
    """dialog 词条在同一 KEY 中的出现序号（entry.line），无则 0。"""

    try:
        return int(entry.get("line") or 0)
    except (TypeError, ValueError):
        return 0


def filter_entries(
    entries: Iterable[Mapping[str, Any]],
    query: str = "",
    kind: str = "",
    file: str = "",
    status: str = "",
) -> list[Mapping[str, Any]]:
    needle = query.strip().casefold()
    result: list[Mapping[str, Any]] = []
    for entry in entries:
        if kind and entry.get("kind") != kind:
            continue
        if file and entry.get("file") != file:
            continue
        if status and entry.get("status") != status:
            continue
        if needle:
            haystack = "\n".join(
                _as_text(entry.get(name))
                for name in ("id", "key", "source", "machine", "manual", "note")
            ).casefold()
            if needle not in haystack:
                continue
        result.append(entry)
    return result


def sort_entries(
    entries: Sequence[Mapping[str, Any]], column: str, reverse: bool = False
) -> list[Mapping[str, Any]]:
    if column == "key":
        key_func: Callable[[Mapping[str, Any]], Any] = lambda e: _as_text(
            e.get("key")
        ).casefold()
    elif column == "file":
        key_func = lambda e: (_as_text(e.get("file")).casefold(), _as_text(e.get("key")).casefold())
    elif column == "source":
        key_func = lambda e: _as_text(e.get("source")).casefold()
    elif column == "machine":
        key_func = lambda e: _as_text(e.get("machine")).casefold()
    elif column == "manual":
        key_func = lambda e: effective_text(e).casefold()
    elif column == "status":
        key_func = lambda e: (
            STATUS_ORDER.get(_as_text(e.get("status")), 99),
            _as_text(e.get("key")).casefold(),
        )
    else:
        return list(entries)
    try:
        return sorted(entries, key=key_func, reverse=reverse)
    except TypeError:
        return sorted(entries, key=lambda e: _as_text(key_func(e)), reverse=reverse)


def compute_stats(entries: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    total = len(entries)
    machine_done = 0
    manual_modified = 0
    reviewed = 0
    todo = 0
    for entry in entries:
        machine = _as_text(entry.get("machine")).strip()
        manual = _as_text(entry.get("manual")).strip()
        status = _as_text(entry.get("status"))
        if machine:
            machine_done += 1
        if manual:
            manual_modified += 1
        if status == "reviewed":
            reviewed += 1
        if status == "todo" or (not machine and not manual):
            todo += 1
    return {
        "total": total,
        "machine": machine_done,
        "manual": manual_modified,
        "reviewed": reviewed,
        "todo": todo,
    }


def stats_text(stats: Mapping[str, int]) -> str:
    return (
        f"总计 {stats['total']:,}　|　已机翻 {stats['machine']:,}　|　"
        f"人工修改 {stats['manual']:,}　|　已校对 {stats['reviewed']:,}　|　"
        f"待处理 {stats['todo']:,}"
    )


# ---------------------------------------------------------------------------
# 导出：CSV / Yarn
# ---------------------------------------------------------------------------


def _read_csv_rows(path: Path) -> list[list[str]]:
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle))
    except UnicodeDecodeError as exc:
        raise DataError(f"{path.name} 不是 UTF-8 编码：{exc}") from exc
    except OSError as exc:
        raise DataError(f"无法读取 {path.name}：{exc}") from exc
    if not rows:
        raise DataError(f"{path.name} 是空文件。")
    return rows


def _find_column(header: Sequence[str], names: Sequence[str]) -> int | None:
    wanted = {name.casefold() for name in names}
    for idx, value in enumerate(header):
        if value.strip().casefold() in wanted:
            return idx
    return None


def _pad_rows(rows: list[list[str]]) -> int:
    width = max((len(row) for row in rows), default=0)
    for row in rows:
        if len(row) < width:
            row.extend([""] * (width - len(row)))
    return width


def _prepare_zh_csv(rows: list[list[str]]) -> tuple[int, int]:
    """确保 CSV 带 zhHans 列（追加到最后一列），返回 key/zh 列索引。"""

    _pad_rows(rows)
    header = rows[0]
    key_idx = _find_column(header, ("KEY", "key", "Key"))
    if key_idx is None:
        raise DataError("CSV 缺少 KEY 列，无法导出。")
    zh_idx = _find_column(header, (ZH_COLUMN, "zhhans", "ZHHANS"))
    if zh_idx is None:
        zh_idx = len(header)
        header.append(ZH_COLUMN)
        for row in rows[1:]:
            row.append("")
    return key_idx, zh_idx


def _ensure_lang_zh_row(
    rows: list[list[str]],
    key_idx: int,
    zh_idx: int,
    en_idx: int | None,
    value: str,
) -> bool:
    """Localization CSV 缺少 LANG_ZH 行时补上（紧随最后一个 LANG_* 行）。"""

    header_width = len(rows[0])
    keys = {row[key_idx] for row in rows[1:] if key_idx < len(row)}
    if "LANG_ZH" in keys:
        return False
    row = [""] * header_width
    row[key_idx] = "LANG_ZH"
    if en_idx is not None and en_idx < header_width:
        row[en_idx] = "Chinese (Simplified)"
    row[zh_idx] = value or "简体中文"
    insert_at = len(rows)
    for idx, existing in enumerate(rows[1:], start=1):
        if existing[key_idx].startswith("LANG_"):
            insert_at = idx + 1
    rows.insert(insert_at, row)
    return True


def export_csv_like(
    entries: Sequence[Mapping[str, Any]],
    source_path: Path | None,
    out_path: Path,
    kind: str,
    source_column_names: Sequence[str] = ("enUS", "ENUS", "SOURCE", "source"),
    add_lang_zh: bool = False,
) -> dict[str, Any]:
    """导出 localization.csv / achievements.csv。

    有原始 CSV 时保留全部原始列与行，只在末尾增加/更新 zhHans 列；
    没有原始 CSV 时生成最小三列 KEY,enUS,zhHans。
    """

    index: dict[str, tuple[Mapping[str, Any], str]] = {}
    for entry in entries:
        if entry.get("kind") != kind:
            continue
        key = _as_text(entry.get("key"))
        if not key:
            continue
        index[key] = (entry, export_text(entry))

    lang_value = "简体中文"
    if add_lang_zh:
        lang_item = index.get("LANG_ZH")
        if lang_item is not None:
            lang_entry, lang_text = lang_item
            if (
                lang_text.strip()
                and lang_text.strip() != _as_text(lang_entry.get("source")).strip()
            ):
                lang_value = lang_text

    lang_added = False
    if source_path is not None and source_path.exists():
        rows = _read_csv_rows(source_path)
        key_idx, zh_idx = _prepare_zh_csv(rows)
        header = rows[0]
        source_idx = _find_column(header, source_column_names)
        for row in rows[1:]:
            if key_idx >= len(row):
                continue
            key = row[key_idx]
            if not key:
                continue
            if add_lang_zh and key == "LANG_ZH":
                row[zh_idx] = lang_value
            elif key in index:
                row[zh_idx] = index[key][1]
            elif source_idx is not None and source_idx < len(row):
                # 与 tools/translate.py 一致：未翻译行回退英文原文。
                row[zh_idx] = row[source_idx]
        if add_lang_zh:
            lang_added = _ensure_lang_zh_row(
                rows, key_idx, zh_idx, source_idx, lang_value
            )
    else:
        rows = [["KEY", "enUS", ZH_COLUMN]]
        for key, (entry, text) in index.items():
            if add_lang_zh and key == "LANG_ZH":
                text = lang_value
            rows.append([key, _as_text(entry.get("source")), text])
        if add_lang_zh:
            lang_added = _ensure_lang_zh_row(rows, 0, 2, 1, lang_value)

    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerows(rows)
    atomic_write_text(out_path, buffer.getvalue())
    return {
        "path": str(out_path),
        "rows": max(0, len(rows) - 1),
        "appended": 1 if lang_added else 0,
        "lang_added": lang_added,
        "has_source": bool(source_path is not None and source_path.exists()),
    }


def _sanitize_yarn_text(text: str) -> str:
    """清理 Yarn 文本中的 NUL；真实换行由多行结构表达，不能删除。"""

    return _as_text(text).replace("\x00", "")


def _split_line_ending(line: str) -> tuple[str, str]:
    if line.endswith("\r\n"):
        return line[:-2], "\r\n"
    if line.endswith("\n"):
        return line[:-1], "\n"
    if line.endswith("\r"):
        return line[:-1], "\r"
    return line, ""


@dataclass
class YarnToken:
    kind: str  # "blank" | "line" | "cont"
    key: str = ""
    text: str = ""
    prefix: str = ""  # "line" 时包含 KEY@
    ending: str = ""
    occ: int = 0  # 同一 KEY 在文件中的第几次出现（与 entry.line 对应）


def parse_yarn_tokens(text: str, scene: str) -> list[YarnToken]:
    """按 extract.py 的规则解析 Yarn。

    支持游戏实际使用的 ``§KEY@text``、旧文档的 ``\\x00\\x00KEY@text``，
    以及没有 KEY 前缀的续行（key 形如 ``PREVKEY#cont``）。
    """

    tokens: list[YarnToken] = []
    last_key: str | None = None
    key_counts: dict[str, int] = {}
    cont_counts: dict[str, int] = {}
    for raw_line in text.splitlines(keepends=True):
        body, ending = _split_line_ending(raw_line)
        if body == "":
            tokens.append(YarnToken("blank", ending=ending))
            continue
        if "@" not in body:
            stem = last_key or f"{scene}_ORPHAN"
            occurrence = cont_counts.get(stem, 0)
            cont_counts[stem] = occurrence + 1
            key = f"{stem}#cont" if occurrence == 0 else f"{stem}#cont{occurrence + 1}"
            tokens.append(YarnToken("cont", key=key, text=body, ending=ending))
            continue
        prefix, text_value = body.split("@", 1)
        if prefix.startswith(YARN_PREFIX):
            key = prefix[len(YARN_PREFIX) :]
        elif prefix.startswith(LEGACY_YARN_PREFIX):
            key = prefix[len(LEGACY_YARN_PREFIX) :]
        else:
            key = prefix
        occurrence = key_counts.get(key, 0)
        key_counts[key] = occurrence + 1
        tokens.append(
            YarnToken(
                "line",
                key=key,
                text=text_value,
                prefix=prefix + "@",
                ending=ending,
                occ=occurrence,
            )
        )
        last_key = key
    return tokens


def _find_dialog_source(source_dir: Path, scene: str) -> Path | None:
    if not source_dir.is_dir():
        return None
    mapping = {p.name.casefold(): p for p in source_dir.glob("*.yarn")}
    for candidate in (
        f"{scene}_enUS.yarn",
        f"{scene}_enus.yarn",
        f"{scene}.yarn",
    ):
        found = mapping.get(candidate.casefold())
        if found is not None:
            return found
    wanted = scene.casefold()
    for name, path in mapping.items():
        stem = Path(name).stem
        match = re.match(r"^(?P<scene>.+?)_enus$", stem, re.IGNORECASE)
        if match and match.group("scene").casefold() == wanted:
            return path
    return None


def export_dialog_yarn(
    entries: Sequence[Mapping[str, Any]],
    scene: str,
    source_path: Path | None,
    out_path: Path,
) -> dict[str, Any]:
    """按英文 Yarn 行序导出 <SCENE>_zhHans.yarn。"""

    scene_key = scene.casefold()
    by_pair: dict[tuple[str, int], str] = {}
    key_counts: Counter[str] = Counter()
    for entry in entries:
        if entry.get("kind") != "dialog":
            continue
        key = _as_text(entry.get("key"))
        if not key:
            continue
        if _as_text(entry.get("file")).casefold() == scene_key:
            by_pair[(key, entry_occurrence(entry))] = export_text(entry)
            key_counts[key] += 1
    by_key = {
        key: text
        for (key, _occ), text in by_pair.items()
        if key_counts[key] == 1
    }

    lines_out: list[str] = []
    translated = 0
    changed = 0
    total = 0
    has_source = bool(source_path is not None and source_path.exists())

    if has_source:
        try:
            with open(source_path, "r", encoding="utf-8-sig", newline="") as handle:
                content = handle.read()
        except UnicodeDecodeError as exc:
            raise DataError(f"{source_path.name} 不是 UTF-8 编码：{exc}") from exc
        except OSError as exc:
            raise DataError(f"无法读取 {source_path.name}：{exc}") from exc

        for token in parse_yarn_tokens(content, scene):
            total += 1
            if token.kind == "blank":
                lines_out.append(token.ending)
                continue
            lookup_key = token.key
            text = by_pair.get((lookup_key, token.occ))
            if text is None and lookup_key != lookup_key.strip():
                text = by_pair.get((lookup_key.strip(), token.occ))
            if text is None:
                text = by_key.get(lookup_key)
            if text is not None:
                clean = _sanitize_yarn_text(text)
                lines_out.append(token.prefix + clean + token.ending)
                translated += 1
                if clean != token.text:
                    changed += 1
            else:
                lines_out.append(token.prefix + token.text + token.ending)

    appended = 0
    if not has_source:
        # 没有英文原文时按词条生成完整的 Yarn 文件。
        # 有原文时保持原文件的行/KEY 对应关系，不追加原文中不存在的行。
        for (key, _occ), text in by_pair.items():
            clean = _sanitize_yarn_text(text)
            if "#cont" in key:
                lines_out.append(clean + "\r\n")
            else:
                lines_out.append(YARN_PREFIX + key + "@" + clean + "\r\n")
            appended += 1

    atomic_write_text(out_path, "".join(lines_out))
    return {
        "path": str(out_path),
        "lines": total + appended,
        "translated": translated,
        "changed": changed,
        "appended": appended,
        "has_source": has_source,
    }


def export_all(
    doc: Document,
    data_dir: str | os.PathLike[str],
    out_dir: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    data_path = Path(data_dir)
    source_dir = data_path / "source"
    output = Path(out_dir) if out_dir is not None else data_path / "zhHans"
    output.mkdir(parents=True, exist_ok=True)

    result: dict[str, Any] = {
        "out_dir": str(output),
        "localization": export_csv_like(
            doc.entries,
            source_dir / "localization.csv",
            output / "localization.csv",
            "ui",
            add_lang_zh=True,
        ),
        "achievements": export_csv_like(
            doc.entries,
            source_dir / "achievements.csv",
            output / "achievements.csv",
            "achievement",
        ),
        "dialog": [],
    }

    source_dialog = source_dir / "dialog"
    scenes: dict[str, str] = {}
    if source_dialog.is_dir():
        for path in source_dialog.glob("*.yarn"):
            match = re.match(r"^(?P<scene>.+?)_enus$", path.stem, re.IGNORECASE)
            if match:
                scene = match.group("scene")
            elif re.search(r"_[A-Za-z]{2}[A-Za-z]{2}$", path.stem):
                # 其他语言（jaJP/plPL 等）不是导出基准，跳过。
                continue
            else:
                scene = path.stem
            scenes.setdefault(scene.casefold(), scene)
    for entry in doc.entries:
        if entry.get("kind") != "dialog":
            continue
        scene = _as_text(entry.get("file"))
        if scene:
            scenes.setdefault(scene.casefold(), scene)

    dialog_dir = output / "dialog"
    for scene in sorted(scenes.values(), key=str.casefold):
        info = export_dialog_yarn(
            doc.entries,
            scene,
            _find_dialog_source(source_dialog, scene),
            dialog_dir / f"{scene}_zhHans.yarn",
        )
        info["scene"] = scene
        result["dialog"].append(info)

    return result


def export_summary(result: Mapping[str, Any]) -> str:
    loc = result["localization"]
    ach = result["achievements"]
    dialog = result["dialog"]
    changed = sum(int(item.get("changed", 0)) for item in dialog)
    appended = sum(int(item.get("appended", 0)) for item in dialog)
    return (
        f"导出目录：{result['out_dir']}\n\n"
        f"localization.csv：{loc['rows']:,} 行"
        f"{'（含原始 CSV）' if loc['has_source'] else '（无原始 CSV，已生成）'}\n"
        f"achievements.csv：{ach['rows']:,} 行"
        f"{'（含原始 CSV）' if ach['has_source'] else '（无原始 CSV，已生成）'}\n"
        f"dialog：{len(dialog)} 个文件，实际变更 {changed:,} 行，追加 {appended:,} 行"
    )


# ---------------------------------------------------------------------------
# 导入：CSV / Yarn
# ---------------------------------------------------------------------------


@dataclass
class ImportReport:
    updated: int = 0
    skipped: int = 0
    missing: int = 0
    files: int = 0
    messages: list[str] = field(default_factory=list)

    def merge(self, other: "ImportReport") -> None:
        self.updated += other.updated
        self.skipped += other.skipped
        self.missing += other.missing
        self.files += other.files
        self.messages.extend(other.messages)


def _entry_index(
    entries: Sequence[Mapping[str, Any]], kind: str | None = None
) -> dict[str, list[Mapping[str, Any]]]:
    index: dict[str, list[Mapping[str, Any]]] = {}
    for entry in entries:
        if kind and entry.get("kind") != kind:
            continue
        key = _as_text(entry.get("key")).strip()
        if key:
            index.setdefault(key, []).append(entry)
    return index


def _apply_import_text(entry: dict[str, Any], text: str) -> bool:
    text = _as_text(text)
    changed = _as_text(entry.get("manual")) != text
    entry["manual"] = text
    if text.strip():
        if entry.get("status") != "reviewed":
            entry["status"] = "reviewed"
            changed = True
    elif entry.get("status") not in ("machine", "todo"):
        entry["status"] = "machine" if _as_text(entry.get("machine")).strip() else "todo"
        changed = True
    return changed


def import_csv_file(
    doc: Document,
    path: str | os.PathLike[str],
    kind_hint: str | None = None,
) -> ImportReport:
    file_path = Path(path)
    rows = _read_csv_rows(file_path)
    _pad_rows(rows)
    header = rows[0]
    key_idx = _find_column(header, ("KEY", "key"))
    zh_idx = _find_column(header, (ZH_COLUMN, "zhhans"))
    if key_idx is None:
        raise DataError(f"{file_path.name} 缺少 KEY 列。")
    if zh_idx is None:
        raise DataError(f"{file_path.name} 缺少 zhHans 列，无法导入。")

    index = _entry_index(doc.entries, kind_hint)
    report = ImportReport(files=1)
    for row in rows[1:]:
        if key_idx >= len(row) or zh_idx >= len(row):
            report.skipped += 1
            continue
        key = row[key_idx].strip()
        text = row[zh_idx]
        if not key:
            report.skipped += 1
            continue
        if not text.strip():
            report.skipped += 1
            continue
        targets = index.get(key)
        if not targets:
            report.missing += 1
            continue
        applied = False
        skipped = False
        for entry in targets:
            if text.strip() and text.strip() == _as_text(entry.get("source")).strip():
                # 导出时未翻译条目会回退英文原文，导入时不要把英文冻结成人工译文。
                skipped = True
                continue
            _apply_import_text(entry, text)  # type: ignore[arg-type]
            applied = True
        if applied:
            report.updated += 1
        elif skipped:
            report.skipped += 1
    return report


def _scene_from_yarn_name(name: str) -> str:
    stem = Path(name).stem
    match = re.match(r"^(?P<scene>.+?)_zhhans$", stem, re.IGNORECASE)
    if match:
        return match.group("scene")
    match = re.match(r"^(?P<scene>.+?)_[A-Za-z]{2}[A-Za-z]{2}$", stem)
    if match:
        return match.group("scene")
    return stem


def _iter_yarn_records(path: Path, scene: str) -> Iterable[tuple[str, int, str]]:
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as handle:
            content = handle.read()
    except UnicodeDecodeError as exc:
        raise DataError(f"{path.name} 不是 UTF-8 编码：{exc}") from exc
    except OSError as exc:
        raise DataError(f"无法读取 {path.name}：{exc}") from exc

    for token in parse_yarn_tokens(content, scene):
        if token.kind in ("line", "cont"):
            yield token.key.strip(), token.occ, token.text


def import_yarn_file(
    doc: Document, path: str | os.PathLike[str]
) -> ImportReport:
    file_path = Path(path)
    stem = file_path.stem
    language = re.search(
        r"_([A-Za-z]{2}[A-Za-z]{2}|zhhans|zhhant)$", stem, re.IGNORECASE
    )
    if language and language.group(1).casefold() != "zhhans":
        raise DataError(
            f"{file_path.name} 看起来是 {language.group(1)} 语言文件；"
            "请导入 <SCENE>_zhHans.yarn。"
        )
    scene = _scene_from_yarn_name(file_path.name)
    scene_key = scene.casefold()

    by_pair: dict[tuple[str, int], list[Mapping[str, Any]]] = {}
    by_scene_key: dict[str, list[Mapping[str, Any]]] = {}
    key_counts: Counter[str] = Counter()
    for entry in doc.entries:
        if entry.get("kind") != "dialog":
            continue
        key = _as_text(entry.get("key")).strip()
        if not key:
            continue
        if _as_text(entry.get("file")).casefold() == scene_key:
            by_scene_key.setdefault(key, []).append(entry)
            key_counts[key] += 1
            by_pair.setdefault((key, entry_occurrence(entry)), []).append(entry)

    report = ImportReport(files=1)
    for key, occurrence, text in _iter_yarn_records(file_path, scene):
        if not key or not text.strip():
            report.skipped += 1
            continue
        targets = by_pair.get((key, occurrence))
        if not targets and key_counts.get(key) == 1:
            targets = by_scene_key.get(key)
        if not targets:
            report.missing += 1
            continue
        applied = False
        skipped = False
        for entry in targets:
            if text.strip() and text.strip() == _as_text(entry.get("source")).strip():
                skipped = True
                continue
            _apply_import_text(entry, text)  # type: ignore[arg-type]
            applied = True
        if applied:
            report.updated += 1
        elif skipped:
            report.skipped += 1
    return report


def import_zhhans_dir(
    doc: Document, zhhans_dir: str | os.PathLike[str]
) -> ImportReport:
    root = Path(zhhans_dir)
    report = ImportReport()
    if not root.is_dir():
        report.messages.append(f"目录不存在：{root}")
        return report

    for name, kind in (("localization.csv", "ui"), ("achievements.csv", "achievement")):
        path = root / name
        if not path.exists():
            continue
        try:
            part = import_csv_file(doc, path, kind_hint=kind)
        except DataError as exc:
            report.messages.append(f"{name}：{exc}")
            continue
        report.merge(part)

    dialog_dir = root / "dialog"
    if dialog_dir.is_dir():
        for path in sorted(dialog_dir.glob("*.yarn")):
            try:
                part = import_yarn_file(doc, path)
            except DataError as exc:
                report.messages.append(f"dialog/{path.name}：{exc}")
                continue
            report.merge(part)

    return report


# ---------------------------------------------------------------------------
# Tkinter GUI
# ---------------------------------------------------------------------------


def enable_high_dpi() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def pick_font_family(root: Any, candidates: Sequence[str]) -> str:
    try:
        import tkinter.font as tkfont

        available = {name.casefold(): name for name in tkfont.families(root)}
    except Exception:
        available = {}
    for candidate in candidates:
        if candidate.casefold() in available:
            return available[candidate.casefold()]
    try:
        import tkinter.font as tkfont

        return str(tkfont.nametofont("TkDefaultFont").actual("family"))
    except Exception:
        return "TkDefaultFont"


class EditorApp:
    def __init__(self, root: Any, load_result: LoadResult, paths: EditorPaths):
        import tkinter as tk
        import tkinter.font as tkfont
        import tkinter.ttk as ttk
        from tkinter import filedialog, messagebox

        self.tk = tk
        self.ttk = ttk
        self.filedialog = filedialog
        self.messagebox = messagebox
        self.root = root
        self.paths = paths
        self.load_result = load_result
        self.doc = load_result.doc
        self.load_mode = load_result.mode
        self.dirty = False

        self.entry_positions: dict[int, int] = {
            id(entry): idx for idx, entry in enumerate(self.doc.entries)
        }
        self.displayed: list[Mapping[str, Any]] = []
        self.sort_column: str | None = None
        self.sort_reverse = False
        self._insert_generation = 0
        self._insert_job: str | None = None
        self._search_job: str | None = None
        self._editing_entry: dict[str, Any] | None = None
        self._selection_guard = False

        # 先按实际 DPI 设置 Tk 缩放，再创建命名字体，避免高 DPI 下字号偏小。
        try:
            dpi = root.winfo_fpixels("1i")
            if dpi > 0:
                root.tk.call("tk", "scaling", max(1.0, dpi / 72.0))
        except Exception:
            pass

        family = pick_font_family(
            root, ("Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", "TkDefaultFont")
        )
        try:
            default_size = int(tkfont.nametofont("TkDefaultFont").cget("size"))
        except Exception:
            default_size = 10
        if default_size <= 0:
            default_size = 10
        self.base_size = max(9, default_size)
        self.font_normal = tkfont.Font(family=family, size=self.base_size)
        self.font_bold = tkfont.Font(
            family=family, size=self.base_size, weight="bold"
        )
        self.font_title = tkfont.Font(
            family=family, size=self.base_size + 5, weight="bold"
        )
        self.font_italic = tkfont.Font(
            family=family, size=self.base_size, slant="italic"
        )
        mono_family = pick_font_family(
            root, ("Cascadia Mono", "Consolas", "Courier New", family)
        )
        self.font_mono = tkfont.Font(family=mono_family, size=self.base_size - 1)

        self._configure_style()
        self._build_menu()
        self._build_ui()
        self._bind_shortcuts()
        self.refresh_file_filter()
        self.apply_filters()
        self._update_stats()
        self._update_title()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(300, self._show_load_notice)

    # ------------------------------------------------------------------ 样式/布局

    def _configure_style(self) -> None:
        style = self.ttk.Style(self.root)
        if os.name == "nt" and "vista" in style.theme_names():
            try:
                style.theme_use("vista")
            except Exception:
                pass
        linespace = int(self.font_normal.metrics("linespace"))
        style.configure(".", font=self.font_normal)
        style.configure(
            "Treeview",
            font=self.font_normal,
            rowheight=max(linespace + 10, 26),
        )
        style.configure("Treeview.Heading", font=self.font_bold)
        style.configure("Title.TLabel", font=self.font_title)
        style.configure("Hint.TLabel", foreground="#666666")
        style.configure("Stat.TLabel", font=self.font_bold, foreground="#1f4e79")
        style.configure("Danger.TLabel", foreground="#b00020")
        style.configure("Status.TLabel", foreground="#555555")

    def _build_menu(self) -> None:
        menubar = self.tk.Menu(self.root)
        file_menu = self.tk.Menu(menubar, tearoff=False)
        file_menu.add_command(label="保存", accelerator="Ctrl+S", command=self.save)
        file_menu.add_command(label="另存为...", command=lambda: self.save(save_as=True))
        file_menu.add_separator()
        file_menu.add_command(label="重新加载数据", accelerator="F5", command=self.reload_data)
        file_menu.add_separator()
        file_menu.add_command(label="从 data/zhHans 导入...", command=self.import_from_zhhans)
        file_menu.add_command(label="从文件导入 CSV/Yarn...", command=self.import_files)
        file_menu.add_separator()
        file_menu.add_command(label="导出到 data/zhHans", command=self.export_data)
        file_menu.add_command(label="导出到指定目录...", command=lambda: self.export_data(choose_dir=True))
        file_menu.add_separator()
        file_menu.add_command(label="退出", command=self.on_close)
        menubar.add_cascade(label="文件", menu=file_menu)

        edit_menu = self.tk.Menu(menubar, tearoff=False)
        edit_menu.add_command(label="聚焦搜索框", accelerator="Ctrl+F", command=self.focus_search)
        edit_menu.add_command(label="清除筛选", accelerator="Esc", command=self.clear_filters)
        edit_menu.add_separator()
        edit_menu.add_command(label="聚焦人工译文", accelerator="F2", command=self.focus_manual)
        menubar.add_cascade(label="编辑", menu=edit_menu)

        help_menu = self.tk.Menu(menubar, tearoff=False)
        help_menu.add_command(label="使用说明", command=self.show_help)
        help_menu.add_command(label="关于", command=self.show_about)
        menubar.add_cascade(label="帮助", menu=help_menu)
        self.root.config(menu=menubar)

    def _build_ui(self) -> None:
        root = self.root
        root.title(APP_TITLE)
        try:
            sw = root.winfo_screenwidth()
            sh = root.winfo_screenheight()
            width = min(1500, max(1100, int(sw * 0.82)))
            height = min(960, max(720, int(sh * 0.82)))
            x = max(0, (sw - width) // 2)
            y = max(0, (sh - height) // 2)
            root.geometry(f"{width}x{height}+{x}+{y}")
        except Exception:
            root.geometry("1440x900")
        root.minsize(1040, 680)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(3, weight=1)

        # 顶部标题栏
        header = self.ttk.Frame(root, padding=(12, 8, 12, 4))
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(1, weight=1)
        self.ttk.Label(header, text=APP_TITLE, style="Title.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        button_box = self.ttk.Frame(header)
        button_box.grid(row=0, column=2, sticky="e")
        self.ttk.Button(button_box, text="保存 (Ctrl+S)", command=self.save).pack(
            side="left", padx=(0, 6)
        )
        self.ttk.Button(button_box, text="导入", command=self.import_menu).pack(
            side="left", padx=(0, 6)
        )
        self.ttk.Button(button_box, text="导出", command=self.export_data).pack(
            side="left", padx=(0, 6)
        )
        self.ttk.Button(button_box, text="重新加载", command=self.reload_data).pack(
            side="left"
        )

        # 筛选栏
        filters = self.ttk.Frame(root, padding=(12, 2, 12, 4))
        filters.grid(row=1, column=0, sticky="ew")
        filters.columnconfigure(1, weight=1)

        self.ttk.Label(filters, text="搜索：").grid(row=0, column=0, sticky="w")
        self.search_var = self.tk.StringVar()
        self.search_entry = self.ttk.Entry(
            filters, textvariable=self.search_var, width=32
        )
        self.search_entry.grid(row=0, column=1, sticky="ew", padx=(0, 10))
        self.search_var.trace_add("write", self._on_search_changed)

        self.ttk.Label(filters, text="类型：").grid(row=0, column=2, sticky="w")
        self.kind_var = self.tk.StringVar(value="全部")
        self.kind_combo = self.ttk.Combobox(
            filters,
            textvariable=self.kind_var,
            state="readonly",
            width=8,
            values=("全部", "UI", "成就", "对话"),
        )
        self.kind_combo.grid(row=0, column=3, sticky="w", padx=(0, 10))
        self.kind_combo.bind("<<ComboboxSelected>>", lambda _e: self.apply_filters())

        self.ttk.Label(filters, text="文件：").grid(row=0, column=4, sticky="w")
        self.file_var = self.tk.StringVar(value="全部")
        self.file_combo = self.ttk.Combobox(
            filters, textvariable=self.file_var, state="readonly", width=16
        )
        self.file_combo.grid(row=0, column=5, sticky="w", padx=(0, 10))
        self.file_combo.bind("<<ComboboxSelected>>", lambda _e: self.apply_filters())

        self.ttk.Label(filters, text="状态：").grid(row=0, column=6, sticky="w")
        self.status_var = self.tk.StringVar(value="全部")
        self.status_combo = self.ttk.Combobox(
            filters,
            textvariable=self.status_var,
            state="readonly",
            width=8,
            values=("全部", "机翻", "已修改", "已校对", "待处理"),
        )
        self.status_combo.grid(row=0, column=7, sticky="w", padx=(0, 10))
        self.status_combo.bind("<<ComboboxSelected>>", lambda _e: self.apply_filters())

        self.ttk.Button(filters, text="清除筛选", command=self.clear_filters).grid(
            row=0, column=8, sticky="e"
        )

        stat_bar = self.ttk.Frame(root, padding=(12, 0, 12, 4))
        stat_bar.grid(row=2, column=0, sticky="ew")
        stat_bar.columnconfigure(1, weight=1)
        self.stats_var = self.tk.StringVar(value="")
        self.ttk.Label(stat_bar, textvariable=self.stats_var, style="Stat.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        self.count_var = self.tk.StringVar(value="")
        self.ttk.Label(stat_bar, textvariable=self.count_var, style="Hint.TLabel").grid(
            row=0, column=1, sticky="e"
        )

        # 表格
        table_frame = self.ttk.Frame(root, padding=(12, 0, 12, 0))
        table_frame.grid(row=3, column=0, sticky="nsew")
        table_frame.columnconfigure(0, weight=1)
        table_frame.rowconfigure(0, weight=1)

        columns = ("key", "file", "source", "machine", "manual", "status")
        self.tree = self.ttk.Treeview(
            table_frame,
            columns=columns,
            show="headings",
            selectmode="extended",
        )
        headings = {
            "key": "KEY",
            "file": "文件",
            "source": "原文",
            "machine": "机翻",
            "manual": "人工译文",
            "status": "状态",
        }
        widths = {
            "key": 250,
            "file": 130,
            "source": 330,
            "machine": 330,
            "manual": 330,
            "status": 90,
        }
        for column in columns:
            self.tree.heading(
                column,
                text=headings[column],
                command=lambda c=column: self.sort_by(c),
            )
            self.tree.column(
                column,
                width=widths[column],
                minwidth=80,
                stretch=column in ("source", "machine", "manual"),
                anchor="center" if column == "status" else "w",
            )
        self.tree.tag_configure("fallback", font=self.font_italic)
        self.tree.grid(row=0, column=0, sticky="nsew")

        vsb = self.ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview)
        vsb.grid(row=0, column=1, sticky="ns")
        hsb = self.ttk.Scrollbar(
            table_frame, orient="horizontal", command=self.tree.xview
        )
        hsb.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.bind("<Double-1>", self._on_tree_double_click)
        self.tree.bind("<Return>", lambda _e: self.focus_manual())

        # 编辑区
        editor = self.ttk.LabelFrame(root, text="条目编辑", padding=(10, 6, 10, 8))
        editor.grid(row=4, column=0, sticky="ew", padx=12, pady=(8, 4))
        editor.columnconfigure(0, weight=1, uniform="edit")
        editor.columnconfigure(1, weight=1, uniform="edit")
        editor.rowconfigure(1, weight=1)

        self.info_var = self.tk.StringVar(value="未选择条目")
        self.ttk.Label(editor, textvariable=self.info_var, style="Hint.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 4)
        )

        left = self.ttk.Frame(editor)
        left.grid(row=1, column=0, sticky="nsew", padx=(0, 8))
        left.columnconfigure(0, weight=1)
        left.rowconfigure(1, weight=1)
        left.rowconfigure(3, weight=1)
        self.ttk.Label(left, text="原文（只读）").grid(row=0, column=0, sticky="w")
        self.source_text = self.tk.Text(
            left,
            height=4,
            wrap="word",
            font=self.font_normal,
            background="#f4f6f8",
            relief="flat",
            borderwidth=1,
        )
        self.source_text.grid(row=1, column=0, sticky="nsew", pady=(0, 4))
        self.ttk.Label(left, text="机翻（只读）").grid(row=2, column=0, sticky="w")
        self.machine_text = self.tk.Text(
            left,
            height=3,
            wrap="word",
            font=self.font_normal,
            background="#f4f6f8",
            relief="flat",
            borderwidth=1,
        )
        self.machine_text.grid(row=3, column=0, sticky="nsew")
        for widget in (self.source_text, self.machine_text):
            widget.configure(state="disabled")

        right = self.ttk.Frame(editor)
        right.grid(row=1, column=1, sticky="nsew", padx=(8, 0))
        right.columnconfigure(0, weight=1)
        right.rowconfigure(1, weight=1)
        self.ttk.Label(right, text="人工译文（为空时导出使用机翻）").grid(
            row=0, column=0, sticky="w"
        )
        manual_box = self.ttk.Frame(right)
        manual_box.grid(row=1, column=0, sticky="nsew")
        manual_box.columnconfigure(0, weight=1)
        manual_box.rowconfigure(0, weight=1)
        self.manual_text = self.tk.Text(
            manual_box,
            height=8,
            wrap="word",
            font=self.font_normal,
            undo=True,
            relief="solid",
            borderwidth=1,
        )
        self.manual_text.grid(row=0, column=0, sticky="nsew")
        manual_scroll = self.ttk.Scrollbar(
            manual_box, orient="vertical", command=self.manual_text.yview
        )
        manual_scroll.grid(row=0, column=1, sticky="ns")
        self.manual_text.configure(yscrollcommand=manual_scroll.set)
        self.manual_text.bind("<<Modified>>", self._on_manual_modified)
        self.manual_text.configure(state="disabled")

        actions = self.ttk.Frame(right)
        actions.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        self.ttk.Button(actions, text="保存", command=self.save).pack(side="right")
        self.ttk.Button(actions, text="清空人工译文", command=self.clear_manual).pack(
            side="left"
        )
        self.ttk.Label(actions, text="标记为：").pack(side="left", padx=(12, 4))
        self.status_buttons: list[Any] = []
        for status in STATUSES:
            btn = self.ttk.Button(
                actions,
                text=STATUS_LABELS[status],
                command=lambda s=status: self.set_status(s),
            )
            btn.pack(side="left", padx=(0, 4))
            self.status_buttons.append(btn)
        self._set_editor_enabled(False)

        # 状态栏
        status_bar = self.ttk.Frame(root, padding=(12, 2, 12, 4))
        status_bar.grid(row=5, column=0, sticky="ew")
        status_bar.columnconfigure(0, weight=1)
        self.status_message = self.tk.StringVar(value="就绪")
        self.ttk.Label(
            status_bar, textvariable=self.status_message, style="Status.TLabel"
        ).grid(row=0, column=0, sticky="w")
        self.mode_var = self.tk.StringVar(value="")
        self.ttk.Label(status_bar, textvariable=self.mode_var, style="Hint.TLabel").grid(
            row=0, column=1, sticky="e"
        )
        self._update_mode_label()

    def _bind_shortcuts(self) -> None:
        self.root.bind_all("<Control-s>", self._shortcut_save)
        self.root.bind_all("<Control-S>", self._shortcut_save)
        self.root.bind_all("<Control-f>", lambda _e: self.focus_search())
        self.root.bind_all("<Control-F>", lambda _e: self.focus_search())
        self.root.bind_all("<F5>", lambda _e: self.reload_data())
        self.root.bind_all("<F2>", lambda _e: self.focus_manual())
        self.root.bind_all("<Escape>", lambda _e: self.clear_filters())

    def _shortcut_save(self, _event: Any = None) -> str:
        self.save()
        return "break"

    # ------------------------------------------------------------------ 状态提示

    def _update_title(self) -> None:
        marker = "* " if self.dirty else ""
        mode_suffix = {
            "data": "",
            "sample": " — 示例数据",
            "corrupt": " — 数据损坏（仅示例）",
        }.get(self.load_mode, "")
        self.root.title(f"{marker}{APP_TITLE}{mode_suffix}")

    def _update_mode_label(self) -> None:
        if self.load_mode == "data":
            text = f"数据：{self.doc.path}"
        elif self.load_mode == "sample":
            text = "示例数据（未找到 translations.json）"
        else:
            text = "数据损坏，当前为示例数据（保存需另存为）"
        self.mode_var.set(text)

    def _status(self, message: str) -> None:
        self.status_message.set(message)

    def _show_load_notice(self) -> None:
        if self.load_result.mode == "sample":
            self.messagebox.showinfo("示例数据", self.load_result.message)
        elif self.load_result.mode == "corrupt":
            self.messagebox.showerror("数据读取失败", self.load_result.message)
        if self.doc.warnings:
            preview = "\n".join(self.doc.warnings[:12])
            if len(self.doc.warnings) > 12:
                preview += f"\n……另有 {len(self.doc.warnings) - 12} 条警告"
            self.messagebox.showwarning("数据警告", preview)
        self._status(f"已加载 {len(self.doc.entries):,} 条词目")

    def _set_dirty(self, dirty: bool) -> None:
        if self.dirty == dirty:
            return
        self.dirty = dirty
        self._update_title()

    # ------------------------------------------------------------------ 筛选/表格

    def _on_search_changed(self, *_args: Any) -> None:
        if self._search_job is not None:
            try:
                self.root.after_cancel(self._search_job)
            except Exception:
                pass
        self._search_job = self.root.after(200, self.apply_filters)

    def _choice_kind(self) -> str:
        mapping = {"全部": "", "UI": "ui", "成就": "achievement", "对话": "dialog"}
        return mapping.get(self.kind_var.get(), "")

    def _choice_status(self) -> str:
        mapping = {
            "全部": "",
            "机翻": "machine",
            "已修改": "edited",
            "已校对": "reviewed",
            "待处理": "todo",
        }
        return mapping.get(self.status_var.get(), "")

    def _choice_file(self) -> str:
        value = self.file_var.get()
        return "" if value == "全部" else value

    def refresh_file_filter(self) -> None:
        files = sorted(
            {
                _as_text(entry.get("file"))
                for entry in self.doc.entries
                if _as_text(entry.get("file"))
            },
            key=str.casefold,
        )
        values = ["全部"] + files
        self.file_combo.configure(values=values)
        if self.file_var.get() not in values:
            self.file_var.set("全部")

    def apply_filters(self) -> None:
        job = self._search_job
        self._search_job = None
        if job is not None:
            try:
                self.root.after_cancel(job)
            except Exception:
                pass
        self._commit_editor()
        filtered = filter_entries(
            self.doc.entries,
            query=self.search_var.get(),
            kind=self._choice_kind(),
            file=self._choice_file(),
            status=self._choice_status(),
        )
        if self.sort_column:
            filtered = sort_entries(filtered, self.sort_column, self.sort_reverse)
        self.displayed = filtered
        previous = set(self.tree.selection())
        self._populate_tree(filtered, previous)
        self.count_var.set(f"显示 {len(filtered):,} / {len(self.doc.entries):,} 条")
        self._status(f"筛选结果：{len(filtered):,} 条")

    def sort_by(self, column: str) -> None:
        if self.sort_column == column:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_column = column
            self.sort_reverse = False
        self._update_sort_headings()
        self.apply_filters()

    def _update_sort_headings(self) -> None:
        labels = {
            "key": "KEY",
            "file": "文件",
            "source": "原文",
            "machine": "机翻",
            "manual": "人工译文",
            "status": "状态",
        }
        for column, label in labels.items():
            suffix = ""
            if self.sort_column == column:
                suffix = " ▼" if self.sort_reverse else " ▲"
            self.tree.heading(column, text=label + suffix)

    def _tree_values(self, entry: Mapping[str, Any]) -> tuple[tuple[str, ...], tuple[str, ...]]:
        manual = _as_text(entry.get("manual"))
        machine = _as_text(entry.get("machine"))
        source = _as_text(entry.get("source"))
        if manual.strip():
            target = manual
            tags: tuple[str, ...] = ()
        elif machine.strip():
            target = "〔机〕 " + machine
            tags = ("fallback",)
        elif source.strip():
            target = "〔原〕 " + source
            tags = ("fallback",)
        else:
            target = "—"
            tags = ("fallback",)
        values = (
            _as_text(entry.get("key")),
            _as_text(entry.get("file")),
            source,
            machine,
            target,
            STATUS_LABELS.get(_as_text(entry.get("status")), _as_text(entry.get("status"))),
        )
        return values, tags

    def _populate_tree(
        self, entries: Sequence[Mapping[str, Any]], keep_selection: set[str] | None = None
    ) -> None:
        self._insert_generation += 1
        generation = self._insert_generation
        if self._insert_job is not None:
            try:
                self.root.after_cancel(self._insert_job)
            except Exception:
                pass
            self._insert_job = None
        children = self.tree.get_children()
        if children:
            self.tree.delete(*children)

        rows: list[tuple[str, tuple[str, ...], tuple[str, ...]]] = []
        for entry in entries:
            pos = self.entry_positions.get(id(entry))
            if pos is None:
                continue
            values, tags = self._tree_values(entry)
            rows.append((str(pos), values, tags))

        def insert_chunk(start: int) -> None:
            if generation != self._insert_generation:
                return
            chunk = rows[start : start + 500]
            for iid, values, tags in chunk:
                try:
                    self.tree.insert("", "end", iid=iid, values=values, tags=tags)
                except Exception:
                    # 极端情况下 iid 冲突，忽略该行，避免整个界面崩溃。
                    continue
            next_start = start + len(chunk)
            if next_start < len(rows):
                self._insert_job = self.root.after(1, insert_chunk, next_start)
            else:
                self._insert_job = None
                existing = set(self.tree.get_children())
                wanted = [
                    iid for iid in (keep_selection or set()) if iid in existing
                ]
                if wanted:
                    self._selection_guard = True
                    try:
                        self.tree.selection_set(wanted)
                        self.tree.see(wanted[0])
                    finally:
                        self._selection_guard = False
                    self._load_selection()
                else:
                    self._selection_guard = True
                    try:
                        self._editing_entry = None
                        self.info_var.set("未选择条目")
                        self._set_text(self.source_text, "")
                        self._set_text(self.machine_text, "")
                        self._set_text(self.manual_text, "")
                        self._set_editor_enabled(False)
                    finally:
                        self._selection_guard = False

        insert_chunk(0)

    def _update_row(self, entry: dict[str, Any]) -> None:
        pos = self.entry_positions.get(id(entry))
        if pos is None:
            return
        iid = str(pos)
        if not self.tree.exists(iid):
            return
        values, tags = self._tree_values(entry)
        self.tree.item(iid, values=values, tags=tags)

    def _update_stats(self) -> None:
        self.stats_var.set(stats_text(compute_stats(self.doc.entries)))

    def clear_filters(self) -> None:
        self.search_var.set("")
        self.kind_var.set("全部")
        self.file_var.set("全部")
        self.status_var.set("全部")
        self.apply_filters()

    def focus_search(self) -> None:
        self.search_entry.focus_set()
        self.search_entry.select_range(0, "end")

    def focus_manual(self) -> None:
        if self._editing_entry is not None:
            self.manual_text.focus_set()

    # ------------------------------------------------------------------ 选择/编辑

    def _selection_entries(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for iid in self.tree.selection():
            try:
                result.append(self.doc.entries[int(iid)])
            except (ValueError, IndexError):
                continue
        return result

    def _on_tree_select(self, _event: Any = None) -> None:
        if self._selection_guard:
            return
        self._commit_editor()
        self._load_selection()

    def _load_selection(self) -> None:
        selected = self._selection_entries()
        if len(selected) == 1:
            entry = selected[0]
            self._editing_entry = entry
            self.info_var.set(
                f"{entry.get('id', '')}　·　文件 {entry.get('file', '')}　·　"
                f"{KIND_LABELS.get(_as_text(entry.get('kind')), entry.get('kind', ''))}"
            )
            self._set_text(self.source_text, _as_text(entry.get("source")))
            self._set_text(self.machine_text, _as_text(entry.get("machine")))
            self._set_text(self.manual_text, _as_text(entry.get("manual")))
            self.manual_text.edit_modified(False)
            self._set_editor_enabled(True)
        elif selected:
            self._editing_entry = None
            self.info_var.set(f"已选择 {len(selected)} 条词目（可批量设置状态）")
            self._set_text(self.source_text, "")
            self._set_text(self.machine_text, "")
            self._set_text(self.manual_text, "")
            self._set_editor_enabled(False)
            for button in self.status_buttons:
                button.state(["!disabled"])
        else:
            self._editing_entry = None
            self.info_var.set("未选择条目")
            self._set_text(self.source_text, "")
            self._set_text(self.machine_text, "")
            self._set_text(self.manual_text, "")
            self._set_editor_enabled(False)

    def _set_editor_enabled(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        try:
            self.manual_text.configure(state=state)
        except Exception:
            pass
        for button in self.status_buttons:
            if enabled:
                button.state(["!disabled"])
            else:
                button.state(["disabled"])

    def _set_text(self, widget: Any, text: str) -> None:
        state = str(widget.cget("state"))
        if state == "disabled":
            widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        if widget is not self.manual_text:
            widget.configure(state="disabled")

    def _on_manual_modified(self, _event: Any = None) -> None:
        if not self.manual_text.edit_modified():
            return
        # % <<Modified>> 在每次修改时都会触发，这里只提示，真正提交在切换/保存时。
        self._status("人工译文有修改，按 Ctrl+S 或点击保存写入文件")

    def _commit_editor(self, force: bool = False) -> bool:
        entry = self._editing_entry
        if entry is None:
            return False
        try:
            text = self.manual_text.get("1.0", "end-1c")
        except Exception:
            return False
        if not force and not self.manual_text.edit_modified():
            return False
        old = _as_text(entry.get("manual"))
        if text == old:
            self.manual_text.edit_modified(False)
            return False

        entry["manual"] = text
        if text.strip():
            # 人工修改后需要重新校对；已校对条目再次改动也回到已修改。
            entry["status"] = "edited"
        else:
            entry["status"] = "machine" if _as_text(entry.get("machine")).strip() else "todo"
        self._set_dirty(True)
        self.manual_text.edit_modified(False)
        self._update_row(entry)  # type: ignore[arg-type]
        self._update_stats()
        self._status("已记录修改（尚未写入文件）")

        if self._choice_status() and self._choice_status() != entry.get("status"):
            self.root.after(30, self.apply_filters)
        return True

    def _on_tree_double_click(self, event: Any) -> None:
        row = self.tree.identify_row(event.y)
        if row:
            self._commit_editor()
            self.tree.selection_set(row)
            self._load_selection()
            self.manual_text.focus_set()

    def clear_manual(self) -> None:
        if self._editing_entry is None:
            return
        self._set_text(self.manual_text, "")
        self.manual_text.edit_modified(True)
        self._commit_editor(force=True)

    def set_status(self, status: str) -> None:
        selected = self._selection_entries()
        if not selected:
            self._status("请先选择词条")
            return
        self._commit_editor()
        for entry in selected:
            entry["status"] = status
            self._update_row(entry)
        self._set_dirty(True)
        self._update_stats()
        self._status(f"已将 {len(selected)} 条标记为“{STATUS_LABELS.get(status, status)}”")
        if self._choice_status():
            self.root.after(30, self.apply_filters)

    # ------------------------------------------------------------------ 保存/重新加载

    def save(self, save_as: bool = False) -> bool:
        self._commit_editor()
        target: Path | None = None

        if save_as:
            target = self._ask_save_path()
            if target is None:
                return False
        elif self.load_mode == "corrupt":
            self.messagebox.showwarning(
                "需要另存为",
                "当前数据文件读取失败。为保护原文件，请另存为新的 JSON 文件。",
            )
            target = self._ask_save_path(default_name="translations.recovered.json")
            if target is None:
                return False
        elif self.doc.path is None:
            default_target = self.paths.translations
            if self.load_mode == "sample":
                answer = self.messagebox.askyesno(
                    "保存示例数据",
                    f"当前加载的是示例数据。\n\n是否保存到：\n{default_target}\n\n"
                    "（选择“否”可另存到其他位置）",
                )
                if not answer:
                    target = self._ask_save_path()
                    if target is None:
                        return False
                else:
                    target = default_target
                    if target.exists():
                        overwrite = self.messagebox.askyesno(
                            "覆盖文件",
                            f"{target} 已存在，是否覆盖？",
                        )
                        if not overwrite:
                            return False
            else:
                target = self._ask_save_path()
                if target is None:
                    return False
        else:
            target = self.doc.path

        try:
            saved_path = save_document(self.doc, target)
        except DataError as exc:
            self.messagebox.showerror("保存失败", str(exc))
            self._status("保存失败，原文件未被修改")
            return False
        except OSError as exc:
            self.messagebox.showerror("保存失败", f"无法写入文件：{exc}")
            self._status("保存失败，原文件未被修改")
            return False

        self.load_mode = "data"
        self._set_dirty(False)
        self._update_mode_label()
        self._update_title()
        self._status(f"已保存：{saved_path}")
        return True

    def _ask_save_path(self, default_name: str = "translations.json") -> Path | None:
        initial_dir = self.paths.translations.parent
        try:
            initial_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        selected = self.filedialog.asksaveasfilename(
            title="保存翻译数据",
            initialdir=str(initial_dir),
            initialfile=default_name,
            defaultextension=".json",
            filetypes=(("JSON 文件", "*.json"), ("所有文件", "*.*")),
        )
        if not selected:
            return None
        return Path(selected)

    def reload_data(self) -> None:
        self._commit_editor()
        if self.dirty:
            answer = self.messagebox.askyesno(
                "放弃修改",
                "重新加载会丢弃未保存的修改，是否继续？",
            )
            if not answer:
                return
        try:
            result = open_document(self.paths.translations, self.paths.sample)
        except (DataError, OSError) as exc:
            self.messagebox.showerror("重新加载失败", str(exc))
            return

        self._editing_entry = None
        self._set_text(self.manual_text, "")
        self._set_editor_enabled(False)
        self.load_result = result
        self.doc = result.doc
        self.load_mode = result.mode
        self.entry_positions = {
            id(entry): idx for idx, entry in enumerate(self.doc.entries)
        }
        self.dirty = False
        self.sort_column = None
        self.sort_reverse = False
        self._update_sort_headings()
        self.refresh_file_filter()
        self.apply_filters()
        self._update_stats()
        self._update_mode_label()
        self._update_title()
        self._status(f"已重新加载 {len(self.doc.entries):,} 条词目")
        if result.mode == "sample":
            self.messagebox.showinfo("示例数据", result.message)
        elif result.mode == "corrupt":
            self.messagebox.showerror("数据读取失败", result.message)
        if self.doc.warnings:
            self.messagebox.showwarning(
                "数据警告", "\n".join(self.doc.warnings[:12])
            )

    # ------------------------------------------------------------------ 导入/导出

    def import_menu(self) -> None:
        menu = self.tk.Menu(self.root, tearoff=False)
        menu.add_command(label="从 data/zhHans 导入全部", command=self.import_from_zhhans)
        menu.add_command(label="从文件导入 CSV/Yarn...", command=self.import_files)
        try:
            x = self.root.winfo_pointerx()
            y = self.root.winfo_pointery()
        except Exception:
            x = y = 0
        menu.tk_popup(x, y)

    def _report_import(self, report: ImportReport) -> None:
        if report.updated:
            self._set_dirty(True)
            self.refresh_file_filter()
            self.apply_filters()
            self._update_stats()
        lines = [
            f"已更新：{report.updated:,} 条",
            f"跳过：{report.skipped:,} 条",
            f"未匹配：{report.missing:,} 条",
            f"文件：{report.files} 个",
        ]
        if report.messages:
            lines.append("")
            lines.extend(report.messages[:10])
        self.messagebox.showinfo("导入结果", "\n".join(lines))
        if report.updated:
            self._status("导入完成，修改尚未写入 translations.json，请记得保存")

    def import_from_zhhans(self) -> None:
        self._commit_editor()
        directory = self.paths.export_dir
        if not directory.is_dir():
            self.messagebox.showinfo(
                "没有可导入的数据",
                f"目录不存在：\n{directory}\n\n请先导出，或使用“从文件导入”。",
            )
            return
        try:
            report = import_zhhans_dir(self.doc, directory)
        except Exception as exc:
            self.messagebox.showerror("导入失败", f"{exc}")
            return
        self._report_import(report)

    def import_files(self) -> None:
        self._commit_editor()
        selected = self.filedialog.askopenfilenames(
            title="导入 CSV / Yarn",
            initialdir=str(self.paths.export_dir),
            filetypes=(
                ("支持的文件", "*.csv *.yarn"),
                ("CSV 文件", "*.csv"),
                ("Yarn 文件", "*.yarn"),
                ("所有文件", "*.*"),
            ),
        )
        if not selected:
            return
        report = ImportReport()
        for name in selected:
            path = Path(name)
            try:
                if path.suffix.casefold() == ".csv":
                    lowered = path.name.casefold()
                    kind_hint = None
                    if "achievement" in lowered:
                        kind_hint = "achievement"
                    elif "localization" in lowered:
                        kind_hint = "ui"
                    part = import_csv_file(self.doc, path, kind_hint=kind_hint)
                elif path.suffix.casefold() == ".yarn":
                    part = import_yarn_file(self.doc, path)
                else:
                    report.messages.append(f"{path.name}：不支持的文件类型")
                    continue
            except DataError as exc:
                report.messages.append(f"{path.name}：{exc}")
                continue
            report.merge(part)
        self._report_import(report)

    def export_data(self, choose_dir: bool = False) -> None:
        out_dir = self.paths.export_dir
        if choose_dir:
            selected = self.filedialog.askdirectory(
                title="选择导出目录（文件将直接写入该目录）",
                initialdir=str(self.paths.data_dir),
            )
            if not selected:
                return
            out_dir = Path(selected)
        elif out_dir.exists():
            answer = self.messagebox.askyesno(
                "确认导出",
                f"将导出并覆盖：\n{out_dir}\n\n是否继续？",
            )
            if not answer:
                return

        self._commit_editor()
        try:
            self.root.configure(cursor="watch")
            self.root.update_idletasks()
            result = export_all(self.doc, self.paths.data_dir, out_dir)
        except (DataError, OSError) as exc:
            self.messagebox.showerror("导出失败", str(exc))
            self._status("导出失败")
            return
        except Exception as exc:
            self.messagebox.showerror("导出失败", f"{exc}\n\n{traceback.format_exc(limit=3)}")
            self._status("导出失败")
            return
        finally:
            try:
                self.root.configure(cursor="")
            except Exception:
                pass

        self.messagebox.showinfo("导出完成", export_summary(result))
        self._status(f"已导出到 {out_dir}")

    # ------------------------------------------------------------------ 关闭/帮助

    def on_close(self) -> None:
        self._commit_editor()
        if self.dirty:
            answer = self.messagebox.askyesnocancel(
                "未保存的修改",
                "有未保存的修改，是否保存后退出？",
            )
            if answer is None:
                return
            if answer and not self.save():
                return
        self.root.destroy()

    def show_help(self) -> None:
        text = (
            "使用说明\n\n"
            "1. 上方搜索框支持 KEY、原文、机翻、人工译文；输入后延迟 200ms 自动筛选。\n"
            "2. 类型/文件/状态下拉框可组合过滤；点击表头可排序。\n"
            "3. 单击选中词条，在下方编辑人工译文；双击行可直接进入编辑框。\n"
            "4. 人工译文为空时，“人工译文”列会以〔机〕斜体显示机翻，导出也使用机翻。\n"
            "5. 修改人工译文会自动标记为“已修改”；状态按钮可批量标记选中项。\n"
            "6. Ctrl+S 保存，原子写回 data/translations.json；F5 重新加载。\n"
            "7. “导出”生成 data/zhHans/localization.csv、achievements.csv、dialog/*_zhHans.yarn。\n"
            "8. 导入会读取 zhHans 列/Yarn 文本并写入人工译文，导入后仍需保存 JSON。"
        )
        self.messagebox.showinfo("使用说明", text)

    def show_about(self) -> None:
        self.messagebox.showinfo(
            "关于",
            f"{APP_TITLE}\n\n"
            "Wavetale 简体中文汉化项目 · 词条编辑器\n"
            "Python 标准库 Tkinter/ttk，无第三方依赖。\n\n"
            f"数据文件：{self.paths.translations}",
        )


def run_gui(paths: EditorPaths) -> int:
    import tkinter as tk
    from tkinter import messagebox

    if not paths.sample.exists():
        print(f"找不到示例数据：{paths.sample}", file=sys.stderr)
        return 2
    try:
        load_result = open_document(paths.translations, paths.sample)
    except (DataError, OSError) as exc:
        print(f"加载数据失败：{exc}", file=sys.stderr)
        return 2

    root = tk.Tk()
    try:
        EditorApp(root, load_result, paths)
    except Exception:
        traceback.print_exc()
        try:
            messagebox.showerror("启动失败", traceback.format_exc(limit=5))
        except Exception:
            pass
        root.destroy()
        return 1
    root.mainloop()
    return 0


# ---------------------------------------------------------------------------
# 无界面自检
# ---------------------------------------------------------------------------


def run_self_test(paths: EditorPaths) -> int:
    print(f"Python: {sys.version.split()[0]}")
    print(f"示例数据: {paths.sample}")
    doc = load_document(paths.sample)
    if len(doc.entries) < 50:
        raise SystemExit(f"示例数据不足 50 条：{len(doc.entries)}")
    kinds = {entry.get("kind") for entry in doc.entries}
    if not {"ui", "achievement", "dialog"} <= kinds:
        raise SystemExit(f"示例数据未覆盖三种 kind：{sorted(kinds)}")
    stats = compute_stats(doc.entries)
    print(f"加载 {stats['total']} 条：{stats_text(stats)}")

    found = filter_entries(doc.entries, query="candle")
    print(f"搜索 'candle'：{len(found)} 条")
    if not found:
        raise SystemExit("搜索测试失败")

    with tempfile.TemporaryDirectory(prefix="wavetale_editor_selftest_") as tmp:
        tmp_path = Path(tmp)
        test_json = tmp_path / "translations.json"
        save_document(doc, test_json)
        reloaded = load_document(test_json)
        print(f"保存/重载：{len(reloaded.entries)} 条")

        data_dir = tmp_path / "data"
        out_dir = data_dir / "zhHans"
        export_result = export_all(reloaded, data_dir, out_dir)
        print(export_summary(export_result))

        report = import_zhhans_dir(reloaded, out_dir)
        print(
            f"导入回读：更新 {report.updated} 条，跳过 {report.skipped} 条，"
            f"未匹配 {report.missing} 条，文件 {report.files} 个"
        )
        if report.messages:
            for message in report.messages:
                print(f"  警告：{message}")

    print("自检通过。")
    return 0


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Wavetale 简体中文翻译词条编辑器"
    )
    parser.add_argument(
        "--data-dir",
        default=None,
        help="数据目录（默认为项目下 data/）",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="无界面运行核心逻辑自检后退出",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    paths = resolve_paths(args.data_dir)
    if args.self_test:
        try:
            return run_self_test(paths)
        except (DataError, OSError) as exc:
            print(f"自检失败：{exc}", file=sys.stderr)
            return 1
    enable_high_dpi()
    return run_gui(paths)


if __name__ == "__main__":
    raise SystemExit(main())
