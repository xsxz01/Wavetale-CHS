#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Wavetale 简体中文汉化 —— 机器翻译 + 导出 data/zhHans/**。

流程:
  1. 读取 data/translations.json
  2. 找出需要机翻的条目 (manual 为空, machine 为空, source 非空)
  3. 用 Google 免费端点英译中, 结果写入 data/.cache/translate.json (key = sha256(source))
     支持中断续跑, 并发 + 重试 + 直连/代理自动切换
  4. 回写 machine / status (成功 machine, 失败 todo)
  5. 导出 data/zhHans/localization.csv, achievements.csv, dialog/<SCENE>_zhHans.yarn

用法:
  python tools/translate.py                 # 全量: 翻译缺的 + 导出
  python tools/translate.py --limit 100     # 只翻译 100 个唯一原文 (验证用)
  python tools/translate.py --export-only   # 只导出
  python tools/translate.py --force         # 重新机翻 (manual 为空的条目)
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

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
ENDPOINT = "https://translate.googleapis.com/translate_a/single"
ENDPOINT_C5 = "https://clients5.google.com/translate_a/t"
DEFAULT_PROXY = "http://127.0.0.1:10801"
LANG_COLUMN = "zhHans"

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def log(msg: str) -> None:
    print(msg, flush=True)


# --------------------------------------------------------------------------
# 占位符 / 标记保护
# --------------------------------------------------------------------------
# 按优先级排列: [[...]] 要在 <...> 之前? 两者互不重叠, 顺序只影响 token 编号
PROTECT_RE = re.compile(
    r"(?P<nul>\x00)"
    r"|(?P<dbl>\[\[[^\[\]\r\n]{0,300}\]\])"
    r"|(?P<angle><[^<>\r\n]{0,300}>)"
    r"|(?P<brace>\{[^{}\r\n]{0,200}\})"
    r"|(?P<esc>\\[rnt])"
    r"|(?P<ctrl>\r\n|\n|\r|\t)",
    re.S,
)
TOKEN_RE = re.compile(r"\{x(\d+)\}")


def mask_text(text: str) -> tuple[str, list[str]]:
    """把受保护的片段替换成 {x0} {x1} ... 令牌, 返回 (掩码文本, 原文片段列表)。"""
    spans: list[str] = []

    def repl(m: re.Match) -> str:
        spans.append(m.group(0))
        return "{%s%d}" % ("x", len(spans) - 1)

    return PROTECT_RE.sub(repl, text), spans


def unmask_text(text: str, spans: list[str]) -> str | None:
    """还原令牌。若令牌丢失/重复/被破坏则返回 None。"""
    found = [int(n) for n in TOKEN_RE.findall(text)]
    if sorted(found) != list(range(len(spans))):
        return None
    out = text
    for idx, span in enumerate(spans):
        out = out.replace("{x%d}" % idx, span, 1)
    return out


def split_segments(text: str) -> list[tuple[bool, str]]:
    """切成 [(是否受保护, 片段)]。"""
    segs: list[tuple[bool, str]] = []
    pos = 0
    for m in PROTECT_RE.finditer(text):
        if m.start() > pos:
            segs.append((False, text[pos : m.start()]))
        segs.append((True, m.group(0)))
        pos = m.end()
    if pos < len(text):
        segs.append((False, text[pos:]))
    return segs


# --------------------------------------------------------------------------
# Google 翻译客户端
# --------------------------------------------------------------------------
class Translator:
    def __init__(
        self,
        timeout: float = 15.0,
        workers: int = 6,
        proxy: str | None = None,
        rate: float = 2.0,
    ):
        self.timeout = timeout
        self.workers = workers
        self.rate = rate
        self.min_interval = 1.0 / rate if rate > 0 else 0.0
        self._last_request = 0.0
        self._cooldown_until = 0.0
        self._cooldown_level = 0
        self.use_fallback = False
        self.proxy = proxy or os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") \
            or os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy") or DEFAULT_PROXY
        self._lock = threading.Lock()
        self.route = "unknown"  # direct | proxy
        self.direct_failures = 0
        self._openers = {
            "direct": urllib.request.build_opener(urllib.request.ProxyHandler({})),
            "proxy": urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": self.proxy, "https": self.proxy})
            ),
        }
        self.requests = 0
        self.errors = 0
        self._switch_logged = False
        self._probe()

    def _probe(self) -> None:
        """启动时探测一次直连; 不可用则改用代理。"""
        try:
            self.timeout, saved = 5.0, self.timeout
            try:
                self._fetch("hello", "direct")
            finally:
                self.timeout = saved
            self.route = "direct"
            log("[net] 直连可用")
        except Exception:
            self.route = "proxy"
            log(f"[net] 直连不可用, 使用代理 {self.proxy}")

    # -- 限速 / 429 冷却 -------------------------------------------------
    def _pace(self) -> None:
        """全局最小请求间隔 (所有线程共享)。"""
        if self.min_interval <= 0:
            return
        with self._lock:
            now = time.time()
            wait = self._last_request + self.min_interval - now
            if wait > 0:
                self._last_request = now + wait
            else:
                self._last_request = now
        if wait > 0:
            time.sleep(wait)

    def _wait_cooldown(self) -> None:
        while True:
            with self._lock:
                wait = self._cooldown_until - time.time()
            if wait <= 0:
                return
            time.sleep(min(wait, 30.0))

    def _note_429(self) -> None:
        with self._lock:
            self._cooldown_level = min(self._cooldown_level + 1, 6)
            delay = min(300.0, 20.0 * (2 ** (self._cooldown_level - 1)))
            self._cooldown_until = max(self._cooldown_until, time.time() + delay)
            log(f"[net] 被限流 (429), 全局暂停 {delay:.0f}s (level {self._cooldown_level})")

    def _note_success(self) -> None:
        with self._lock:
            if self._cooldown_level > 0:
                self._cooldown_level -= 1

    # -- 单次请求 --------------------------------------------------------
    def _fetch(self, text: str, route: str, api: str = "gtx") -> str:
        if api == "c5":
            params = urllib.parse.urlencode(
                {"client": "dict-chrome-ex", "sl": "en", "tl": "zh-CN", "q": text}
            )
            url = f"{ENDPOINT_C5}?{params}"
        else:
            params = urllib.parse.urlencode(
                {"client": "gtx", "sl": "en", "tl": "zh-CN", "dt": "t", "q": text}
            )
            url = f"{ENDPOINT}?{params}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with self._openers[route].open(req, timeout=self.timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        if api == "c5":
            if isinstance(payload, str):
                return payload
            if isinstance(payload, list):
                out = []
                for item in payload:
                    if isinstance(item, str):
                        out.append(item)
                    elif isinstance(item, list) and item and isinstance(item[0], str):
                        out.append(item[0])
                return "".join(out)
            raise RuntimeError(f"unexpected payload: {str(payload)[:200]}")
        try:
            chunks = payload[0]
        except Exception as exc:
            raise RuntimeError(f"unexpected payload: {str(payload)[:200]}") from exc
        return "".join(seg[0] for seg in chunks if seg and seg[0])

    def _fetch_route(self, text: str, api: str) -> str:
        """先直连 (若可用) 再代理。"""
        with self._lock:
            use_direct = self.route != "proxy" and self.direct_failures < 2
        if use_direct:
            try:
                out = self._fetch(text, "direct", api)
                with self._lock:
                    self.route = "direct"
                    self.direct_failures = 0
                return out
            except urllib.error.HTTPError as exc:
                if exc.code == 429:
                    raise
                with self._lock:
                    self.direct_failures += 1
                    switch = self.direct_failures >= 2 and not self._switch_logged
                    if self.direct_failures >= 2:
                        self.route = "proxy"
                        self._switch_logged = True
                if switch:
                    log(f"[net] 直连失败, 切换到代理 {self.proxy}")
            except Exception:
                with self._lock:
                    self.direct_failures += 1
                    switch = self.direct_failures >= 2 and not self._switch_logged
                    if self.direct_failures >= 2:
                        self.route = "proxy"
                        self._switch_logged = True
                if switch:
                    log(f"[net] 直连失败, 切换到代理 {self.proxy}")
        out = self._fetch(text, "proxy", api)
        with self._lock:
            if self.route == "unknown":
                self.route = "proxy"
        return out

    def _request(self, text: str) -> str:
        """带直连/代理切换 + 端点回退 (gtx -> clients5) 的单次请求。"""
        self._wait_cooldown()
        self._pace()
        with self._lock:
            fallback = self.use_fallback
        apis = ["c5"] if fallback else ["gtx", "c5"]
        last: Exception | None = None
        for api in apis:
            try:
                out = self._fetch_route(text, api)
                if api == "c5" and not fallback:
                    with self._lock:
                        self.use_fallback = True
                    log("[net] gtx 端点被限流, 改用 clients5 端点")
                return out
            except urllib.error.HTTPError as exc:
                last = exc
                if exc.code == 429 and api == "gtx":
                    with self._lock:
                        self.use_fallback = True
                    continue
                if exc.code == 429:
                    self._note_429()
                raise
            except Exception as exc:
                last = exc
                if api == "gtx":
                    continue
                raise
        raise last if last else RuntimeError("no route available")

    # -- 对外: 带重试的翻译 ---------------------------------------------
    def translate(self, text: str, attempts: int = 6) -> str:
        last_exc: Exception | None = None
        for i in range(attempts):
            try:
                with self._lock:
                    self.requests += 1
                out = self._request(text)
                self._note_success()
                return out
            except urllib.error.HTTPError as exc:
                last_exc = exc
                if exc.code in (400, 413):
                    raise
                if exc.code == 429:
                    self._note_429()
                    continue
                wait = min(30.0, 2.0 * (2**i)) + random.uniform(0, 0.5)
            except Exception as exc:  # timeout / URLError / JSON
                last_exc = exc
                wait = min(20.0, 1.5 * (2**i)) + random.uniform(0, 0.5)
            time.sleep(wait)
        with self._lock:
            self.errors += 1
        raise RuntimeError(f"translate failed after {attempts} attempts: {last_exc!r}")

    # -- 带标记保护的高层翻译 -------------------------------------------
    def translate_text(self, text: str) -> str:
        masked, spans = mask_text(text)
        if not masked.strip():
            return text
        if spans:
            try:
                res = self.translate(masked)
                restored = unmask_text(res, spans)
                if restored is not None:
                    return restored
            except Exception:
                pass
            # 回退: 按片段翻译, 只翻纯文本部分
            parts = []
            for protected, chunk in split_segments(text):
                if protected:
                    parts.append(chunk)
                elif not chunk.strip():
                    parts.append(chunk)
                else:
                    parts.append(self.translate(chunk))
            return "".join(parts)
        return self.translate(text)


# --------------------------------------------------------------------------
# 缓存
# --------------------------------------------------------------------------
class Cache:
    def __init__(self, path: str):
        self.path = path
        self.lock = threading.Lock()
        self.data: dict[str, str] = {}
        self.dirty = 0
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    loaded = json.load(fh)
                if isinstance(loaded, dict):
                    self.data = {k: v for k, v in loaded.items() if isinstance(k, str) and isinstance(v, str)}
            except Exception as exc:
                log(f"[warn] 缓存读取失败 ({exc}), 重新开始")

    def get(self, key: str) -> str | None:
        with self.lock:
            return self.data.get(key)

    def put(self, key: str, value: str, autosave: bool = True) -> None:
        with self.lock:
            self.data[key] = value
            self.dirty += 1
            need_save = autosave and self.dirty >= 25
            if need_save:
                self.dirty = 0
                snapshot = dict(self.data)
        if need_save:
            self._write(snapshot)

    def save(self) -> None:
        with self.lock:
            snapshot = dict(self.data)
            self.dirty = 0
        self._write(snapshot)

    def _write(self, snapshot: dict[str, str]) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(snapshot, fh, ensure_ascii=False, sort_keys=True)
        os.replace(tmp, self.path)


# --------------------------------------------------------------------------
# 导出
# --------------------------------------------------------------------------
def quote_csv(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def read_csv_table(text: str):
    """返回 (header_fields, raw_records, rows, trailing_newline)。"""
    from extract import CsvTable

    table = CsvTable(text)
    return table.header, table.records, table.rows, table.trailing_newline


def build_localization_csv(source_text: str, values: dict[str, str]) -> str:
    from extract import CsvTable

    table = CsvTable(source_text)
    header = list(table.header)
    header_record = table.header_record
    if LANG_COLUMN not in header:
        header = header + [LANG_COLUMN]
        header_record = header_record + "," + LANG_COLUMN

    body: list[str] = []
    last_lang_idx = -1
    for rec, row in zip(table.records, table.rows):
        key = row[0]
        if key.startswith("LANG_"):
            last_lang_idx = len(body)
        body.append(rec + "," + quote_csv(values.get(f"ui:{key}") or (row[1] if len(row) > 1 else "")))

    if "LANG_ZH" not in {r[0] for r in table.rows}:
        zh_val = values.get("ui:LANG_ZH") or "简体中文"
        n_lang_cols = len(table.header) - 1  # 原始语言列数 (不含 KEY / zhHans)
        new_row = ",".join(
            ["LANG_ZH"]
            + [quote_csv("Chinese (Simplified)")]
            + [quote_csv("")] * (n_lang_cols - 1)
            + [quote_csv(zh_val)]
        )
        insert_at = last_lang_idx + 1 if last_lang_idx >= 0 else len(body)
        body.insert(insert_at, new_row)

    out_text = header_record + "\r\n" + "\r\n".join(body)
    if table.trailing_newline:
        out_text += "\r\n"
    return out_text


def build_achievements_csv(source_text: str, values: dict[str, str]) -> str:
    from extract import CsvTable

    table = CsvTable(source_text)
    header = list(table.header)
    header_record = table.header_record
    if LANG_COLUMN not in header:
        header_record = header_record + "," + LANG_COLUMN
    lines = [header_record]
    for rec, row in zip(table.records, table.rows):
        key = row[0]
        lines.append(rec + "," + quote_csv(values.get(f"achv:{key}") or (row[1] if len(row) > 1 else "")))
    out_text = "\r\n".join(lines)
    if table.trailing_newline:
        out_text += "\r\n"
    return out_text


def build_yarn(source_text: str, scene: str, values: dict[str, dict]) -> str:
    from extract import parse_yarn

    lines, tokens = parse_yarn(source_text, scene)
    out: list[str] = []
    for raw, tok in zip(lines, tokens):
        if tok is None:
            out.append(raw)
            continue
        if tok["kind"] == "line":
            eid = f"dlg:{scene}:{tok['key']}:{tok['occ']}"
        else:
            eid = f"dlg:{scene}:{tok['key']}:0"
        entry = values.get(eid)
        text = ""
        if entry:
            text = entry.get("manual") or entry.get("machine") or ""
        if not text:
            text = tok["text"]
        out.append(tok["prefix"] + text)
    return "\r\n".join(out)


def export_all(data_dir: str, entries: list[dict], only: str | None = None) -> list[str]:
    by_id = {e["id"]: e for e in entries}
    values = {e["id"]: (e.get("manual") or e.get("machine") or "") for e in entries}
    src_dir = os.path.join(data_dir, "source")
    out_dir = os.path.join(data_dir, LANG_COLUMN)
    os.makedirs(os.path.join(out_dir, "dialog"), exist_ok=True)
    written = []

    if only in (None, "ui"):
        p = os.path.join(src_dir, "localization.csv")
        with open(p, "r", encoding="utf-8", newline="") as fh:
            src = fh.read()
        out = build_localization_csv(src, values)
        dst = os.path.join(out_dir, "localization.csv")
        with open(dst, "w", encoding="utf-8", newline="") as fh:
            fh.write(out)
        written.append(dst)

    if only in (None, "achievement"):
        p = os.path.join(src_dir, "achievements.csv")
        with open(p, "r", encoding="utf-8", newline="") as fh:
            src = fh.read()
        out = build_achievements_csv(src, values)
        dst = os.path.join(out_dir, "achievements.csv")
        with open(dst, "w", encoding="utf-8", newline="") as fh:
            fh.write(out)
        written.append(dst)

    if only in (None, "dialog"):
        for scene in SCENES:
            p = os.path.join(src_dir, "dialog", f"{scene}_enUS.yarn")
            with open(p, "r", encoding="utf-8", newline="") as fh:
                src = fh.read()
            out = build_yarn(src, scene, by_id)
            dst = os.path.join(out_dir, "dialog", f"{scene}_{LANG_COLUMN}.yarn")
            with open(dst, "w", encoding="utf-8", newline="") as fh:
                fh.write(out)
            written.append(dst)
    return written


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------
def load_doc(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def save_doc(path: str, doc: dict) -> None:
    doc["generated_at"] = datetime.now(TZ).isoformat(timespec="seconds")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="机翻 Wavetale 文本并导出 zhHans 数据")
    ap.add_argument("--data", default=DEFAULT_DATA)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--rate", type=float, default=2.0, help="全局每秒最大请求数 (0=不限速)")
    ap.add_argument("--timeout", type=float, default=15.0)
    ap.add_argument("--limit", type=int, default=0, help="最多翻译多少个唯一原文 (0=全部)")
    ap.add_argument("--kinds", default="ui,achievement,dialog", help="只处理这些 kind")
    ap.add_argument("--force", action="store_true", help="已有 machine 也重新翻译")
    ap.add_argument("--export-only", action="store_true")
    ap.add_argument("--no-export", action="store_true")
    ap.add_argument("--proxy", default=None)
    args = ap.parse_args(argv)

    data_dir = os.path.abspath(args.data)
    doc_path = os.path.join(data_dir, "translations.json")
    if not os.path.exists(doc_path):
        log(f"[error] 找不到 {doc_path}, 先运行 tools/extract.py")
        return 2
    doc = load_doc(doc_path)
    entries: list[dict] = doc["entries"]
    kinds = {k.strip() for k in args.kinds.split(",") if k.strip()}

    if args.export_only:
        written = export_all(data_dir, entries)
        log(f"[export] 写出 {len(written)} 个文件")
        for w in written:
            log("  " + w)
        return 0

    # ---- 选目标 ----
    targets = [
        e
        for e in entries
        if e["kind"] in kinds and e["source"].strip() and not e.get("manual") and (args.force or not e.get("machine"))
    ]
    sources = sorted({e["source"] for e in targets})
    if args.limit:
        sources = sources[: args.limit]
        allowed = set(sources)
        targets = [e for e in targets if e["source"] in allowed]

    log(f"[mt] 待翻译条目 {len(targets)} / 唯一原文 {len(sources)} (kind={sorted(kinds)})")

    cache = Cache(os.path.join(data_dir, ".cache", "translate.json"))
    translator = Translator(timeout=args.timeout, workers=args.workers, proxy=args.proxy, rate=args.rate)

    todo = [s for s in sources if not cache.get(hash_source(s))]
    log(f"[mt] 缓存命中 {len(sources) - len(todo)}, 需要请求 {len(todo)}")
    results: dict[str, str] = {}
    failures: dict[str, str] = {}
    if todo:
        t0 = time.time()
        done = 0
        lock = threading.Lock()
        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            futures = {pool.submit(translator.translate_text, s): s for s in todo}
            for fut in as_completed(futures):
                src = futures[fut]
                try:
                    text = fut.result()
                    if not text.strip():
                        raise RuntimeError("empty translation")
                    results[src] = text
                    cache.put(hash_source(src), text)
                except Exception as exc:
                    failures[src] = repr(exc)[:300]
                with lock:
                    done += 1
                    if done % 100 == 0 or done == len(todo):
                        el = time.time() - t0
                        rate = done / el if el else 0
                        eta = (len(todo) - done) / rate if rate else 0
                        log(
                            f"[mt] {done}/{len(todo)}  失败 {len(failures)}  "
                            f"{rate:.1f}/s  已用 {el/60:.1f}min  剩余约 {eta/60:.1f}min"
                        )
        cache.save()

    # ---- 回填 ----
    hit = miss = 0
    for e in targets:
        src = e["source"]
        text = results.get(src) or cache.get(hash_source(src)) or ""
        if text:
            e["machine"] = text
            if not e.get("manual") and e.get("status") not in ("edited", "reviewed"):
                e["status"] = "machine"
            hit += 1
        else:
            e["machine"] = ""
            e["status"] = "todo"
            note = failures.get(src, "")
            if note and "MT failed" not in e.get("note", ""):
                e["note"] = (e.get("note") + " | " if e.get("note") else "") + "MT failed: " + note
            miss += 1
    save_doc(doc_path, doc)
    log(f"[mt] 回填成功 {hit}, 失败 {miss}, 缓存条目 {len(cache.data)}")

    fail_path = os.path.join(data_dir, ".cache", "mt_failures.json")
    if failures:
        with open(fail_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(failures, fh, ensure_ascii=False, indent=2, sort_keys=True)
        log(f"[mt] 失败清单 -> {fail_path}")
    elif os.path.exists(fail_path):
        os.remove(fail_path)

    if not args.no_export:
        written = export_all(data_dir, entries)
        log(f"[export] 写出 {len(written)} 个文件")
    return 0


def hash_source(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()


if __name__ == "__main__":
    sys.exit(main())
