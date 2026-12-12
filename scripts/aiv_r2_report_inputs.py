"""第 2 回の出現率を、無償レポート作成（aiv_make_free_report.py）が読む形の CSV に変換する。読み取り専用の入力 → 新しいフォルダへ出力のみ。

入力: 第 2 回の出現率 CSV（r2_appearance_rate_top7.csv）、第 1 回の 01_category_rates.csv（分野の並びの基準）
出力: <out>/01_rates_overall.csv   （第 1 回の追加値と同じ列。metric_type=overall_scope_rate、scope=national/region_block/prefecture）
      <out>/01_category_rates.csv  （同。scope=all_scopes、category_name は第 1 回と同じ表記・並び）
使い方: py scripts\\aiv_r2_report_inputs.py --rates <r2 CSV> --r1-category <第1回 01_category_rates.csv> --out <出力フォルダ>
数値は変換だけ。計算し直さない・補わない。分母は元 CSV の valid_response_count のまま。
"""
import argparse
import sys
from pathlib import Path

import pandas as pd

OVERALL_SCOPES = ("national", "region_block", "prefecture")
R2_NAME_FIX = {}  # 第 2 回と第 1 回で分野名が違う場合に書く（現在は同一表記: 海・マリンレジャー ほか）


def convert(rates: pd.DataFrame, r1_cat: pd.DataFrame):
    order = list(r1_cat.category_name.unique())
    r = rates.copy()
    r["category_name"] = r["category_name"].map(lambda x: R2_NAME_FIX.get(x, x) if isinstance(x, str) else x)
    for col in ("municipality_id", "scope", "appearance_count", "valid_response_count", "appearance_rate"):
        if col not in r.columns:
            raise SystemExit(f"STOP: 第 2 回の CSV に列 {col} がありません")
    blank = r["category_id"].isna() | (r["category_id"].astype(str).str.strip() == "")
    ov = r[blank & r.scope.isin(OVERALL_SCOPES)].copy()
    ov["metric_type"] = "overall_scope_rate"
    ov["value_status"] = "VALUE"
    ov["scope_target_name"] = ov["scope_target_name"].fillna("")
    cat = r[(~blank) & (r.scope == "all_scopes")].copy()
    miss = sorted(set(cat.category_name) - set(order)) + sorted(set(order) - set(cat.category_name))
    if miss:
        raise SystemExit(f"STOP: 第 2 回と第 1 回で分野名が一致しません: {miss}（R2_NAME_FIX に対応を書く）")
    cat["metric_type"] = "category_scope_rate"
    cat["value_status"] = "VALUE"
    cat["scope_target_name"] = cat["scope_target_name"].fillna("")
    # 第 1 回と同じ並び（分野の順番は同率の並べ方に効く: D-093）
    cat["_o"] = cat.category_name.map(order.index)
    cat = cat.sort_values(["municipality_id", "_o"]).drop(columns="_o")
    ov_cols = ["municipality_id", "scope", "scope_target_name", "metric_type", "appearance_count", "valid_response_count", "appearance_rate", "value_status"]
    cat_cols = ["municipality_id", "scope", "scope_target_name", "category_name", "metric_type", "appearance_count", "valid_response_count", "appearance_rate", "value_status"]
    return ov[ov_cols], cat[cat_cols], order


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rates", required=True)
    ap.add_argument("--r1-category", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"STOP: 出力フォルダが空ではありません（上書きしない）: {out}")
    rates = pd.read_csv(a.rates, encoding="utf-8-sig")
    r1 = pd.read_csv(a.r1_category, encoding="utf-8-sig", usecols=["category_name"])
    ov, cat, order = convert(rates, r1)
    out.mkdir(parents=True, exist_ok=True)
    ov.to_csv(out / "01_rates_overall.csv", index=False, encoding="utf-8-sig")
    cat.to_csv(out / "01_category_rates.csv", index=False, encoding="utf-8-sig")
    print(f"01_rates_overall.csv {len(ov)} 行 / 01_category_rates.csv {len(cat)} 行 / 分野の並び: {order}")


if __name__ == "__main__":
    sys.exit(main())
