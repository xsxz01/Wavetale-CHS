#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Wavetale 简体中文汉化 —— 原始文本提取 + translations.json 结构生成。

用法:
    python tools/extract.py [--game <游戏根目录>] [--data <data 目录>] [--assets <resources.assets>]

做三件事:
  1. 从 resources.assets 提取 TextAsset:
       Localization            -> data/source/localization.csv
       Achievements            -> data/source/achievements.csv
       <SCENE>_enUS (Yarn)     -> data/source/dialog/<SCENE>_enUS.yarn
  2. 解析上述文件, 生成/更新 data/translations.json (entries 结构见 docs/DATA_SCHEMA.md)。
     已存在的条目按 id 合并, 保留 machine / manual / status / note, 不会覆盖人工译文。
  3. 输出统计。

注意: TextAsset.m_Script 是 UnityPy 用 utf-8/surrogateescape 解码出来的 str,
      每行对话文本以 U+00A7 (§) 开头 (TECH_NOTES 里记作 \\x00\\x00 的那个前缀),
      这里原样保留, 不做任何转换。
"""

from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import io
import json
import os
import sys
from datetime import datetime, timezone, timedelta

DEFAULT_GAME = r"D:\Program Files (x86)\Steam\steamapps\common\Wavetale"
DEFAULT_DATA = r"D:\Workspace\Wavetale_chs\data"

SCENES = [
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
]

TZ = timezone(timedelta(hours=8))
LINE_PREFIX = "\u00a7"  # 对话行前缀, 原样保留


# --------------------------------------------------------------------------
# Unity 资源读取
# --------------------------------------------------------------------------
def load_text_assets(assets_path: str) -> dict[str, str]:
    """返回 {TextAsset 名称: m_Script}。"""
    import UnityPy

    env = UnityPy.load(assets_path)
    result: dict[str, str] = {}
    for obj in env.objects:
        if obj.type.name != "TextAsset":
            continue
        try:
            data = obj.read()
        except Exception as exc:  # pragma: no cover - 防御性
            print(f"[warn] 读取 TextAsset(path_id={obj.path_id}) 失败: {exc}", file=sys.stderr)
            continue
        name = getattr(data, "m_Name", None)
        script = getattr(data, "m_Script", None)
        if not name or not isinstance(script, str):
            continue
        result[name] = script
    return result


def write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        fh.write(text)


# --------------------------------------------------------------------------
# CSV 解析 (保留原始记录文本, 记录内可能有跨行字段)
# --------------------------------------------------------------------------
def split_csv_records(text: str) -> list[str]:
    """按引号感知的方式把整份 CSV 切成原始记录 (不含行分隔符)。

    原始文件用 CRLF 分隔记录, 但个别字段内部含有 CRLF, 所以必须跟踪引号状态。
    返回的记录保留原始文本, 便于后面逐条追加列时做到字节级保真。
    """
    records: list[str] = []
    buf: list[str] = []
    in_quotes = False
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            if in_quotes and i + 1 < n and text[i + 1] == '"':
                buf.append('""')
                i += 2
                continue
            in_quotes = not in_quotes
            buf.append(ch)
            i += 1
            continue
        if not in_quotes:
            if text.startswith("\r\n", i):
                records.append("".join(buf))
                buf = []
                i += 2
                continue
            if ch == "\n":
                records.append("".join(buf))
                buf = []
                i += 1
                continue
            if ch == "\r":
                records.append("".join(buf))
                buf = []
                i += 1
                continue
        buf.append(ch)
        i += 1
    if buf:
        records.append("".join(buf))
    return records


def parse_csv_fields(record: str) -> list[str]:
    return next(csv.reader(io.StringIO(record, newline="")), [])


class CsvTable:
    """保留原始记录文本的 CSV 表。"""

    def __init__(self, text: str):
        raw_records = split_csv_records(text)
        self.header_record = raw_records[0] if raw_records else ""
        self.header = parse_csv_fields(self.header_record) if raw_records else []
        self.trailing_newline = text.endswith("\n")
        self.records: list[str] = []
        self.rows: list[list[str]] = []
        for rec in raw_records[1:]:
            if rec == "" and not raw_records[-1:]:
                continue
            fields = parse_csv_fields(rec)
            if not fields or (len(fields) == 1 and fields[0] == ""):
                continue  # 末尾空记录 / 空行
            self.records.append(rec)
            self.rows.append(fields)
        self.raw_records = raw_records


# --------------------------------------------------------------------------
# Yarn 解析
# --------------------------------------------------------------------------
def parse_yarn(text: str, scene: str):
    """把 Yarn 文本拆成行结构, 并对每一行做分类。

    返回 (lines, tokens):
      lines  : 原始行列表 (不含 CRLF)
      tokens : 与 lines 等长的列表, 元素为 None (空行/非文本) 或 dict:
                 {kind: "line"|"cont", key, occ, text, prefix}
               kind="line": 以 §KEY@ 开头的标准本地化行
               kind="cont": 没有 KEY 前缀的续行 (纯文本, 也需要翻译)
    """
    lines = text.split("\r\n")
    tokens: list = [None] * len(lines)

    key_counts: collections.Counter = collections.Counter()
    cont_counts: collections.Counter = collections.Counter()
    last_key = None

    for idx, raw in enumerate(lines):
        if raw == "":
            continue
        if "@" not in raw:
            # 续行: 纯文本, 归属上一行的 KEY
            stem = last_key or f"{scene}_ORPHAN"
            occ = cont_counts[stem]
            cont_counts[stem] += 1
            key = f"{stem}#cont" if occ == 0 else f"{stem}#cont{occ + 1}"
            tokens[idx] = {
                "kind": "cont",
                "key": key,
                "occ": 0,
                "text": raw,
                "prefix": "",
            }
            continue
        prefix, text_ = raw.split("@", 1)
        key = prefix[len(LINE_PREFIX):] if prefix.startswith(LINE_PREFIX) else prefix
        occ = key_counts[key]
        key_counts[key] += 1
        tokens[idx] = {
            "kind": "line",
            "key": key,
            "occ": occ,
            "text": text_,
            "prefix": prefix + "@",
        }
        last_key = key
    return lines, tokens


def build_dialog_entries(scene: str, text: str) -> list[dict]:
    _lines, tokens = parse_yarn(text, scene)
    entries = []
    for tok in tokens:
        if tok is None:
            continue
        if tok["kind"] == "line":
            eid = f"dlg:{scene}:{tok['key']}:{tok['occ']}"
            note = ""
        else:
            eid = f"dlg:{scene}:{tok['key']}:0"
            note = "continuation line (no KEY@ prefix in source)"
        entries.append(
            {
                "id": eid,
                "kind": "dialog",
                "file": scene,
                "key": tok["key"],
                "line": tok["occ"],
                "source": tok["text"],
                "machine": "",
                "manual": "",
                "status": "machine",
                "note": note,
            }
        )
    return entries


# --------------------------------------------------------------------------
# translations.json
# --------------------------------------------------------------------------
def load_previous(path: str) -> dict[str, dict]:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            doc = json.load(fh)
    except Exception as exc:
        print(f"[warn] 无法读取已有 translations.json ({exc}), 将重新生成", file=sys.stderr)
        return {}
    return {e["id"]: e for e in doc.get("entries", []) if isinstance(e, dict) and "id" in e}


def merge_entry(old: dict | None, new: dict) -> dict:
    """把新解析出的条目与旧条目合并: 原文相同则保留译文/状态, 原文变化则丢弃机翻。"""
    if not old:
        return new
    if old.get("source") == new["source"]:
        merged = dict(new)
        for field in ("machine", "manual", "status", "note"):
            merged[field] = old.get(field, new[field])
        return merged
    # 原文变了: 人工译文保留, 机翻作废
    merged = dict(new)
    merged["manual"] = old.get("manual", "")
    if merged["manual"]:
        merged["status"] = old.get("status", "edited")
    if old.get("note", "").startswith("continuation"):
        merged["note"] = new["note"]
    return merged


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="提取 Wavetale 本地化原始文本并生成 translations.json")
    ap.add_argument("--game", default=DEFAULT_GAME, help="游戏根目录")
    ap.add_argument("--data", default=DEFAULT_DATA, help="data 目录")
    ap.add_argument("--assets", default=None, help="resources.assets 路径 (默认 <game>/Wavetale_Data/resources.assets)")
    args = ap.parse_args(argv)

    assets = args.assets or os.path.join(args.game, "Wavetale_Data", "resources.assets")
    if not os.path.exists(assets):
        print(f"[error] 找不到 {assets}", file=sys.stderr)
        return 2
    data_dir = os.path.abspath(args.data)
    source_dir = os.path.join(data_dir, "source")
    dialog_dir = os.path.join(source_dir, "dialog")
    os.makedirs(dialog_dir, exist_ok=True)

    print(f"[1/4] 读取 {assets}")
    assets_map = load_text_assets(assets)

    required = ["Localization", "Achievements"] + [f"{s}_enUS" for s in SCENES]
    missing = [n for n in required if n not in assets_map]
    if missing:
        print(f"[error] 资源中缺少 TextAsset: {missing}", file=sys.stderr)
        return 3

    # ---- 写原始数据 ----
    print("[2/4] 写出 data/source/**")
    write_text(os.path.join(source_dir, "localization.csv"), assets_map["Localization"])
    write_text(os.path.join(source_dir, "achievements.csv"), assets_map["Achievements"])
    for scene in SCENES:
        write_text(os.path.join(dialog_dir, f"{scene}_enUS.yarn"), assets_map[f"{scene}_enUS"])

    # ---- 解析 ----
    print("[3/4] 解析 CSV / Yarn")
    entries: list[dict] = []
    stats: collections.Counter = collections.Counter()

    loc = CsvTable(assets_map["Localization"])
    keys = [r[0] for r in loc.rows]
    for row in loc.rows:
        key = row[0]
        source = row[1] if len(row) > 1 else ""
        entries.append(
            {
                "id": f"ui:{key}",
                "kind": "ui",
                "file": "Localization",
                "key": key,
                "source": source,
                "machine": "",
                "manual": "",
                "status": "machine",
                "note": "",
            }
        )
    stats["ui"] = len(loc.rows)
    stats["ui_dup_keys"] = len(keys) - len(set(keys))

    ach = CsvTable(assets_map["Achievements"])
    for row in ach.rows:
        key = row[0]
        source = row[1] if len(row) > 1 else ""
        entries.append(
            {
                "id": f"achv:{key}",
                "kind": "achievement",
                "file": "Achievements",
                "key": key,
                "source": source,
                "machine": "",
                "manual": "",
                "status": "machine",
                "note": "",
            }
        )
    stats["achievement"] = len(ach.rows)

    # LANG_ZH: 源文本固定为英文名, 实际显示值由翻译/导出决定
    if not any(e["key"] == "LANG_ZH" for e in entries if e["kind"] == "ui"):
        entries.append(
            {
                "id": "ui:LANG_ZH",
                "kind": "ui",
                "file": "Localization",
                "key": "LANG_ZH",
                "source": "Chinese (Simplified)",
                "machine": "",
                "manual": "",
                "status": "machine",
                "note": "新增语言行, 导出为 LANG_ZH 行 (zhHans=简体中文)",
            }
        )
        stats["ui_added_lang_zh"] = 1

    for scene in SCENES:
        scene_entries = build_dialog_entries(scene, assets_map[f"{scene}_enUS"])
        entries.extend(scene_entries)
        stats[f"dialog_{scene}"] = len(scene_entries)
    stats["dialog"] = sum(stats[f"dialog_{s}"] for s in SCENES)
    stats["dialog_cont"] = sum(
        1 for e in entries if e["kind"] == "dialog" and "continuation" in e.get("note", "")
    )

    ids = [e["id"] for e in entries]
    dups = [i for i, c in collections.Counter(ids).items() if c > 1]
    if dups:
        print(f"[error] translations.json id 重复: {dups[:10]}", file=sys.stderr)
        return 4

    # ---- 合并旧数据 ----
    out_path = os.path.join(data_dir, "translations.json")
    previous = load_previous(out_path)
    merged_entries = [merge_entry(previous.get(e["id"]), e) for e in entries]

    doc = {
        "version": 1,
        "generated_at": datetime.now(TZ).isoformat(timespec="seconds"),
        "entries": merged_entries,
    }
    os.makedirs(data_dir, exist_ok=True)
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, out_path)

    kept = sum(1 for e in merged_entries if e["id"] in previous)
    stats["ui"] = sum(1 for e in merged_entries if e["kind"] == "ui")
    stats["achievement"] = sum(1 for e in merged_entries if e["kind"] == "achievement")
    stats["dialog"] = sum(1 for e in merged_entries if e["kind"] == "dialog")
    stats["entries_total"] = len(merged_entries)
    stats["entries_preserved"] = kept
    stats["unique_sources"] = len({e["source"] for e in merged_entries})
    stats["empty_sources"] = sum(1 for e in merged_entries if not e["source"].strip())

    print("[4/4] 完成")
    print(json.dumps(dict(stats), ensure_ascii=False, indent=2))
    print(f"-> {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
