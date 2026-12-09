#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第 2 回 出現率測定（ChatGPT）: Batch の結果 JSONL を読み、形式を検査して行ごとの表にする。

【重要】API は呼ばない。API キーも扱わない。結果 JSONL は読み取りのみ（変更・再保存しない）。
範囲: 回答の「形式」の検査と、実トークン数からの実費の集計まで。
      自治体マスターとの照合（範囲外の停止を含む。D-105・D-108）は、別の工程（未作成）。
      ここでは自治体名を「原文のまま」出力し、照合・正規化はしない。

回答形式: 「N位｜自治体名｜観光スポット名（複数は「、」区切り）｜この順位に選んだ理由」
          （全角の縦棒。半角 | も読めるが、flag に記録する）
検出して記録するもの（止めない。D-107）:
  malformed_row（4 区切りでない）、rank_out_of_range（1〜10 以外）、duplicate_rank、
  duplicate_municipality_text（同じ表記の自治体が複数順位）、empty_reason（理由が空・「—」だけ）、
  over_200_chars（自治体名・スポット・理由の合計が 200 字超）、halfwidth_pipe
回答単位で記録するもの:
  response_not_completed（status が completed でない）、truncated（max_output_tokens で途中終了）、
  no_rows（「N位｜」の行が 0）、rank_gap（1 から連続していない）、http_error / api_error
Batch の結果の形（公式ガイドの記述: id・custom_id・response{status_code, request_id, body}・error）は確認済み。
body の中身（output・usage の細部）は Responses API の一般形に従う。GPT-6 系での実物は未確認のため、
読めない場合は response 単位に shape_unrecognized を記録し、推測で補わない。
"""
import argparse
import csv
import hashlib
import json
import os
import re
import sys
from collections import Counter

# Batch 料金（USD / 100 万トークン。入力, 出力）。aiv_r2_make_batch_input.py と同じ値（2026-12-01 公式ページ）。
BATCH_PRICE_USD_PER_MTOK = {
    "gpt-6-luna": (0.05, 0.25),
    "gpt-6.1-terra": (0.50, 2.50),
}
JPY_PER_USD = 160  # 仮定
ROW_RE = re.compile(r"^\s*(\d{1,2})\s*位\s*([｜|])(.*)$")
EMPTY_REASON = {"", "—", "——", "―", "-", "－", "なし", "特になし"}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def extract_text(body):
    """Responses API の body から、回答テキストと状態を取り出す。読めなければ None。"""
    if not isinstance(body, dict):
        return None
    texts = []
    out = body.get("output")
    if not isinstance(out, list):
        return None
    for item in out:
        if isinstance(item, dict) and item.get("type") == "message":
            for c in item.get("content") or []:
                if isinstance(c, dict) and c.get("type") == "output_text" and isinstance(c.get("text"), str):
                    texts.append(c["text"])
    return "\n".join(texts)


def parse_rows(text):
    """回答テキストから順位の行を取り出す。戻り値: [(行番号, rank, fields[3], flags[])]"""
    rows = []
    for ln, line in enumerate(text.splitlines(), start=1):
        m = ROW_RE.match(line)
        if not m:
            continue
        rank = int(m.group(1))
        sep = m.group(2)
        rest = m.group(3)
        parts = [p.strip() for p in re.split(r"[｜|]", rest, maxsplit=2)]
        flags = []
        if sep == "|":
            flags.append("halfwidth_pipe")
        if len(parts) != 3:
            flags.append("malformed_row")
            parts = (parts + ["", "", ""])[:3]
        rows.append((ln, rank, parts, flags))
    return rows


def check_rows(rows):
    """行ごとの flag を付ける（in place）。回答単位の flag のリストを返す。"""
    resp_flags = []
    rank_count = Counter(r[1] for r in rows)
    muni_count = Counter(r[2][0] for r in rows if r[2][0])
    for r in rows:
        ln, rank, parts, flags = r
        muni, spots, reason = parts
        if not 1 <= rank <= 10:
            flags.append("rank_out_of_range")
        if rank_count[rank] > 1:
            flags.append("duplicate_rank")
        if muni and muni_count[muni] > 1:
            flags.append("duplicate_municipality_text")
        if reason.strip() in EMPTY_REASON:
            flags.append("empty_reason")
        if len(muni) + len(spots) + len(reason) > 200:
            flags.append("over_200_chars")
    if not rows:
        resp_flags.append("no_rows")
    else:
        ranks = sorted(set(r[1] for r in rows if 1 <= r[1] <= 10))
        if ranks != list(range(1, len(ranks) + 1)):
            resp_flags.append("rank_gap")
    return resp_flags


def process(results_path):
    resp_out, row_out = [], []
    seen_ids = Counter()
    with open(results_path, encoding="utf-8") as f:
        for lineno, line in enumerate(f, start=1):
            if not line.strip():
                continue
            rec = json.loads(line)
            cid = rec.get("custom_id", "")
            seen_ids[cid] += 1
            resp = rec.get("response") or {}
            body = resp.get("body")
            flags = []
            status_code = resp.get("status_code")
            if rec.get("error"):
                flags.append("api_error")
            if status_code is not None and status_code != 200:
                flags.append("http_error")
            text = extract_text(body)
            status = body.get("status") if isinstance(body, dict) else None
            incomplete = ""
            if isinstance(body, dict) and isinstance(body.get("incomplete_details"), dict):
                incomplete = body["incomplete_details"].get("reason") or ""
            usage = (body or {}).get("usage") if isinstance(body, dict) else None
            in_tok = out_tok = reasoning_tok = None
            if isinstance(usage, dict):
                in_tok = usage.get("input_tokens")
                out_tok = usage.get("output_tokens")
                det = usage.get("output_tokens_details")
                if isinstance(det, dict):
                    reasoning_tok = det.get("reasoning_tokens")
            model = body.get("model", "") if isinstance(body, dict) else ""
            nrows = 0
            if text is None:
                if "api_error" not in flags and "http_error" not in flags:
                    flags.append("shape_unrecognized")
            else:
                if status != "completed":
                    flags.append("response_not_completed")
                if incomplete == "max_output_tokens":
                    flags.append("truncated")
                rows = parse_rows(text)
                flags += check_rows(rows)
                nrows = len(rows)
                for ln, rank, parts, rflags in rows:
                    row_out.append({
                        "question_id": cid, "rank": rank, "municipality_raw": parts[0],
                        "spots_raw": parts[1], "reason_raw": parts[2],
                        "flags": ";".join(rflags), "text_line": ln})
            resp_out.append({
                "question_id": cid, "result_line": lineno, "model": model, "status": status or "",
                "incomplete_reason": incomplete, "rows": nrows,
                "input_tokens": in_tok if in_tok is not None else "",
                "output_tokens": out_tok if out_tok is not None else "",
                "reasoning_tokens": reasoning_tok if reasoning_tok is not None else "",
                "flags": ";".join(flags)})
    dups = [k for k, v in seen_ids.items() if v > 1]
    return resp_out, row_out, dups


def write_csv(path, rows, fields):
    if os.path.exists(path):
        raise SystemExit("既に存在します（上書きしません）: %s" % path)
    with open(path, "x", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def summarize(resp_out, row_out, dups, expected_ids=None):
    cnt = Counter()
    for r in resp_out:
        for fl in filter(None, r["flags"].split(";")):
            cnt["response:" + fl] += 1
    for r in row_out:
        for fl in filter(None, r["flags"].split(";")):
            cnt["row:" + fl] += 1
    n = len(resp_out)
    s = {
        "responses": n, "rows": len(row_out),
        "responses_with_any_flag": sum(1 for r in resp_out if r["flags"]),
        "rows_with_any_flag": sum(1 for r in row_out if r["flags"]),
        "flag_counts": dict(sorted(cnt.items())),
        "duplicate_custom_ids": dups,
    }
    if expected_ids is not None:
        got = set(r["question_id"] for r in resp_out)
        s["missing_question_ids"] = sorted(expected_ids - got)
        s["unexpected_question_ids"] = sorted(got - expected_ids)
    models = Counter(r["model"] for r in resp_out)
    s["models_in_results"] = dict(models)
    tin = sum(int(r["input_tokens"]) for r in resp_out if r["input_tokens"] != "")
    tout = sum(int(r["output_tokens"]) for r in resp_out if r["output_tokens"] != "")
    trs = sum(int(r["reasoning_tokens"]) for r in resp_out if r["reasoning_tokens"] != "")
    s["tokens"] = {"input": tin, "output_incl_reasoning": tout, "reasoning": trs,
                   "responses_without_usage": sum(1 for r in resp_out if r["input_tokens"] == "")}
    cost = None
    # 結果の model 名はスナップショット名が付くことがある。価格表のキーで前方一致を試し、無ければ計算しない。
    keys = [k for k in BATCH_PRICE_USD_PER_MTOK if all(m.startswith(k) for m in models if m)]
    if len(models) >= 1 and len(keys) == 1:
        pin, pout = BATCH_PRICE_USD_PER_MTOK[keys[0]]
        usd = (tin * pin + tout * pout) / 1e6
        cost = {"price_table_key": keys[0], "usd": round(usd, 4), "jpy_at_160": round(usd * JPY_PER_USD, 1),
                "note": "結果ファイルの usage からの計算。Batch 料金表の値は公式ページ読み取り（要・請求画面との照合）。"}
    s["actual_cost_estimate"] = cost
    return s


def main(argv=None):
    ap = argparse.ArgumentParser(description="第 2 回出現率の Batch 結果を読み、形式を検査する（API は呼ばない）")
    ap.add_argument("--results", required=True, help="Batch の output JSONL（読み取りのみ）")
    ap.add_argument("--questions", help="質問一覧 CSV（欠け・想定外の ID の検査に使う。読み取りのみ）")
    ap.add_argument("--out-dir", required=True, help="出力フォルダ（既存ファイルは上書きしない）")
    ap.add_argument("--tag", required=True, help="出力ファイル名の識別子（例: trial_luna_none）")
    a = ap.parse_args(argv)

    expected = None
    if a.questions:
        with open(a.questions, encoding="utf-8-sig", newline="") as f:
            expected = set(r["question_id"].strip() for r in csv.DictReader(f))
    resp_out, row_out, dups = process(a.results)
    summ = summarize(resp_out, row_out, dups, expected)
    summ["results_file"] = os.path.basename(a.results)
    summ["results_sha256"] = sha256_file(a.results)
    summ["scope_note"] = "形式の検査のみ。自治体マスターとの照合・範囲外の判定は未実施（別工程）。"
    os.makedirs(a.out_dir, exist_ok=True)
    p1 = os.path.join(a.out_dir, "r2_responses_%s.csv" % a.tag)
    p2 = os.path.join(a.out_dir, "r2_rows_%s.csv" % a.tag)
    p3 = os.path.join(a.out_dir, "r2_summary_%s.json" % a.tag)
    for p in (p1, p2, p3):
        if os.path.exists(p):
            raise SystemExit("既に存在します（上書きしません）: %s" % p)
    write_csv(p1, resp_out, ["question_id", "result_line", "model", "status", "incomplete_reason", "rows",
                             "input_tokens", "output_tokens", "reasoning_tokens", "flags"])
    write_csv(p2, row_out, ["question_id", "rank", "municipality_raw", "spots_raw", "reason_raw", "flags",
                            "text_line"])
    with open(p3, "x", encoding="utf-8") as f:
        json.dump(summ, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(json.dumps(summ, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
