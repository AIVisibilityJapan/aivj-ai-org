#!/usr/bin/env python3
"""共通資産台帳の「共通ポインタ」を、正式ルートの現行ポインタから作る・検査する（案 B 段階 1〜2。設計: 文書/設計/共通資産台帳_案B_設計案.md）。

共通ポインタは「索引だけ」。台帳ファイルの写しは置かない。正本は正式ルートの現行ポインタで、食い違ったら正式ルートが正。
置き場: データ/private/05-測定データ/03-共通資産台帳/（共通ポインタ.json、履歴/、測定回の固定記録/、README.md）。

使い方（リポジトリ直下。PowerShell）:
  py scripts\\aiv_common_pointer.py --formal-root "<...\\AI Visibility>"                    # 表示だけ（何も書かない）
  py scripts\\aiv_common_pointer.py --formal-root "<...>" --check                           # 既存の共通ポインタと現行の一致を検査（0: 一致, 1: 食い違い）
  py scripts\\aiv_common_pointer.py --formal-root "<...>" --write --approval-ref "<承認番号>"  # 共通ポインタを書く（変わったときは履歴にも追記）
  --out-dir で置き場を変えられる（試験用）。既存の履歴・README は上書きも削除もしない。
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "データ/private/05-測定データ/03-共通資産台帳"
FORMAL_REL = "データ/private/05-測定データ/AIV_FORMAL_ROOT_20261114/AI Visibility"
KEYS = ("master", "alias", "relation", "selector", "gate")


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def build_pointer(files: dict, ver: dict, formal_root: Path, now: str, approval_ref: str = "") -> dict:
    out = {}
    for k in KEYS:
        p = Path(files[k])
        out[k] = {"path_relative_to_formal_root": p.relative_to(formal_root).as_posix(), "sha256": sha256(p), "bytes": p.stat().st_size}
    return {"schema": "common_asset_pointer_v1", "note": "索引のみ。台帳ファイルの写しではない。正本は正式ルートの現行ポインタ（食い違ったら正式ルートが正）。手で編集しない。",
            "generated_at": now, "approval_ref": approval_ref, "versions": ver, "files": out}


def same_content(a: dict, b: dict) -> bool:
    """生成時刻と承認番号を除いた中身（版・パス・SHA）が同じか。"""
    f = lambda d: (d.get("versions"), d.get("files"))
    return f(a) == f(b)


def load_resolve():
    p = Path(__file__).resolve().parent / "aiv_extract_candidates_one_v3.py"
    s = importlib.util.spec_from_file_location("aiv_extract_v3", p)
    m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
    return m.resolve


def main(argv=None, resolver=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--formal-root", required=True)
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT))
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--approval-ref", default="")
    ap.add_argument("--now", default=None, help="試験用の固定時刻")
    a = ap.parse_args(argv)
    fr, out = Path(a.formal_root), Path(a.out_dir)
    files, ver = (resolver or load_resolve())(fr)
    now = a.now or datetime.now(timezone(timedelta(hours=9))).isoformat(timespec="seconds")
    cur = build_pointer(files, ver, fr, now, a.approval_ref)
    ptr = out / "共通ポインタ.json"
    old = json.loads(ptr.read_text(encoding="utf-8")) if ptr.is_file() else None
    if a.check:
        if old is None:
            print(f"共通ポインタが無い: {ptr}"); return 1
        if same_content(old, cur):
            print("OK: 共通ポインタは正式ルートの現行ポインタと一致"); return 0
        print("NG: 共通ポインタが現行と食い違い（正式ルートが正。--write で作り直す）。")
        print(f"  共通ポインタの版: {old.get('versions')}\n  現行の版        : {cur['versions']}"); return 1
    if not a.write:
        print(json.dumps(cur, ensure_ascii=False, indent=2)); return 0
    if old is not None and same_content(old, cur):
        print("変更なし（共通ポインタは現行と同じ）。何も書きません。"); return 0
    if not a.approval_ref:
        print("STOP: --approval-ref（承認番号）が必要です。"); return 1
    (out / "履歴").mkdir(parents=True, exist_ok=True)
    (out / "測定回の固定記録").mkdir(parents=True, exist_ok=True)
    text = json.dumps(cur, ensure_ascii=False, indent=2) + "\n"
    h = out / "履歴" / f"共通ポインタ_selector{ver.get('selector')}_CA{ver.get('common_asset')}_{now.replace(':', '').replace('-', '')[:15]}.json"
    if h.exists():
        print(f"STOP: 履歴に同名があります（上書きしません）: {h}"); return 1
    h.write_text(text, encoding="utf-8")
    ptr.write_text(text, encoding="utf-8")
    print(f"書きました: {ptr}\n履歴: {h}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
