#!/usr/bin/env python3
"""共通資産台帳（master・alias・relation・selector スロット・Gate 判定表）の「現行版」との一致検査。読み取り専用。

目的: 他のチャット・作業で、古い版の台帳（旧い入力フォルダ・過去の版のフォルダ・stage のコピー）を土台や根拠に使わないようにする。
現行版の定義は、正式ルートの現行ポインタ（aiv_extract_candidates_one_v3.py の resolve）だけ。コピーは、どれも「その時点の写し」で、現行とは限らない。
判定は SHA-256 で行う（ファイル名・フォルダ名・版の文字列は信用しない。例: Gate は版番号が上がってもファイルが同じことがある）。

使い方（リポジトリ直下）:
  py scripts\\aiv_assert_current.py --formal-root "<...\\AI Visibility>" <ファイルまたはフォルダ> [...]
    フォルダは直下の台帳ファイル（common_tourism_asset_master_*／common_tourism_asset_alias_*／common_asset_municipality_relation_*／
    diagnostic_selector_*／gate_municipality_status_*）だけを調べる。
  終了コード 0: 調べた台帳がすべて現行と一致、または台帳ファイルが 1 つも無い（その旨を表示）。 1: 古い（現行と違う）台帳が 1 つでもある。
  --quiet で一致のときの表示を減らす。何も書き換えない・削除しない。
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import sys
from pathlib import Path

PATTERNS = {
    "master": "common_tourism_asset_master_",
    "alias": "common_tourism_asset_alias_",
    "relation": "common_asset_municipality_relation_",
    "selector": "diagnostic_selector_",
    "gate": "gate_municipality_status_",
}
JP = {"master": "共通資産 master", "alias": "別名 alias", "relation": "自治体との関係 relation", "selector": "selector スロット", "gate": "Gate 判定表"}


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def kind_of(name: str):
    for k, pre in PATTERNS.items():
        if name.startswith(pre) and name.lower().endswith(".csv"):
            return k
    return None


def collect(paths):
    files = []
    for p in map(Path, paths):
        if p.is_dir():
            files += [q for q in sorted(p.iterdir()) if q.is_file() and kind_of(q.name)]
        elif p.is_file():
            files.append(p)
        else:
            raise SystemExit(f"STOP: 見つかりません: {p}")
    return files


def compare(current: dict, files):
    """current: {論理名: Path}。戻り値: [(Path, 種類 or None, 結果)] 結果は CURRENT / STALE / NOT_LEDGER。"""
    cur_sha = {k: sha256(Path(v)) for k, v in current.items()}
    out = []
    for f in files:
        k = kind_of(f.name)
        if k is None:
            out.append((f, None, "NOT_LEDGER"))
            continue
        out.append((f, k, "CURRENT" if sha256(f) == cur_sha[k] else "STALE"))
    return out


def load_resolver():
    here = Path(__file__).resolve().parent
    spec = importlib.util.spec_from_file_location("aiv_extract_v3", here / "aiv_extract_candidates_one_v3.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m.resolve


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--formal-root", required=True, type=Path)
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("paths", nargs="+")
    a = ap.parse_args(argv)
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass
    current, ver = load_resolver()(a.formal_root)
    print(f"現行版: selector {ver['selector']} / Common Asset {ver['common_asset']} / alias {ver['alias']} / Gate {ver['gate']}")
    res = compare(current, collect(a.paths))
    ledger = [r for r in res if r[2] != "NOT_LEDGER"]
    stale = [r for r in ledger if r[2] == "STALE"]
    for f, k, st in ledger:
        if st == "STALE" or not a.quiet:
            print(f"  {'古い（使用禁止）' if st == 'STALE' else '現行と一致'}: {JP[k]}  {f}")
    if not ledger:
        print("台帳ファイルが 1 つもありません（検査対象なし）。")
        return 0
    if stale:
        print(f"STOP: 古い台帳が {len(stale)} 件あります。この版は土台にも根拠にも使わず、現行を取り直してください"
              "（py scripts\\aiv_extract_candidates_one_v3.py --formal-root <正式ルート> --show-resolved の files を使う）。")
        return 1
    print("OK: 調べた台帳は、すべて現行版と一致しています。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
