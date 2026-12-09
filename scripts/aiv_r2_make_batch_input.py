#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第 2 回 出現率測定（ChatGPT）: OpenAI Batch の入力ファイル（JSONL）を作る。

【重要】このスクリプトは API を呼ばない。API キーも扱わない（読まない・書かない）。
        費用が出るのは、人間（社長または測定側）が作成した JSONL を Batch に送った時点。
        送る前に、費用の見積もり（実件数ベース）の提示と社長の承認が必要（OPERATING_RULES §3）。

入力  : 第 2 回の質問一覧 CSV（aiv_r2_build_question_list.py の出力）。読み取りのみ。変更しない。
出力  : 1 モデルにつき 1 つの JSONL（Batch は 1 ファイル 1 モデル）と、条件・件数・SHA を書いた manifest（JSON）。
        既存ファイルは上書きしない。

リクエスト本文（POST /v1/responses）:
    {"model": ..., "input": <質問文>, "reasoning": {"effort": "none"|"low"}, "max_output_tokens": N}
  - reasoning は必ず明示する（省略すると GPT-6 系は既定の medium になり、思考トークンが課金される）。
  - text.format は付けない（第 2 回の回答形式は JSON ではなくパイプ区切りの文章）。
  - 温度などのサンプリング引数・tools（検索）は付けない（第 1 回の方針どおり。可否は公式未確認）。
決定: 判断ログ D-116（試行は reasoning none。none で問題が多いときだけ low を追加で試す）。
公式仕様の確認: プロジェクト記録「GPT-6 系の Batch リクエスト形式の確認（2026-12-01）」。
"""
import argparse
import csv
import hashlib
import json
import os
import sys
from datetime import datetime, timezone

# Batch 料金（USD / 100 万トークン。入力, 出力）。標準料金の 50%（OpenAI モデルページの記述）。
# 値は 2026-12-01 の公式ページ読み取り。実行前に必ず再確認する。
BATCH_PRICE_USD_PER_MTOK = {
    "gpt-6-luna": (0.05, 0.25),
    "gpt-6.1-terra": (0.50, 2.50),
}
ALLOWED_EFFORT = ("none", "low")  # medium 以上は、社長の判断が出るまで作らない
MAX_REQUESTS_PER_BATCH = 50_000
MAX_FILE_BYTES = 200 * 1024 * 1024
DEFAULT_MAX_OUTPUT_TOKENS = 4000  # 暫定。10 位×200 字＋前置きに足りる見込みだが実測ではない
INPUT_TOKENS_PER_CHAR = (0.6, 1.0)   # 仮定（トークナイザ未確認）
OUTPUT_TOKENS_PER_QUESTION = (600, 1500)  # 仮定（実測ではない。画面の試し打ちからの幅）
JPY_PER_USD = 160  # 仮定


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_questions(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise SystemExit("質問一覧が空です: %s" % path)
    for col in ("question_id", "question_text"):
        if col not in rows[0]:
            raise SystemExit("必須の列がありません: %s" % col)
    seen = set()
    for i, r in enumerate(rows, start=2):
        qid = r["question_id"].strip()
        if not qid:
            raise SystemExit("question_id が空です（%d 行目）" % i)
        if len(qid) > 64:
            raise SystemExit("question_id が長すぎます（%d 行目）" % i)
        if qid in seen:
            raise SystemExit("question_id が重複しています: %s" % qid)
        seen.add(qid)
        if not r["question_text"].strip():
            raise SystemExit("質問文が空です: %s" % qid)
    return rows


def build_request(row, model, effort, max_output_tokens):
    return {
        "custom_id": row["question_id"].strip(),
        "method": "POST",
        "url": "/v1/responses",
        "body": {
            "model": model,
            "input": row["question_text"],
            "reasoning": {"effort": effort},
            "max_output_tokens": max_output_tokens,
        },
    }


def estimate_cost(rows, model):
    pin, pout = BATCH_PRICE_USD_PER_MTOK[model]
    chars = sum(len(r["question_text"]) for r in rows)
    n = len(rows)
    in_lo, in_hi = chars * INPUT_TOKENS_PER_CHAR[0], chars * INPUT_TOKENS_PER_CHAR[1]
    out_lo, out_hi = n * OUTPUT_TOKENS_PER_QUESTION[0], n * OUTPUT_TOKENS_PER_QUESTION[1]
    lo = (in_lo * pin + out_lo * pout) / 1e6
    hi = (in_hi * pin + out_hi * pout) / 1e6
    return {
        "questions": n, "input_chars": chars,
        "input_tokens_range": [round(in_lo), round(in_hi)],
        "output_tokens_range": [out_lo, out_hi],
        "usd_range": [round(lo, 3), round(hi, 3)],
        "jpy_range": [round(lo * JPY_PER_USD), round(hi * JPY_PER_USD)],
        "basis": "仮定: 入力 %.1f〜%.1f トークン/字、出力 %d〜%d トークン/問、%d 円/ドル。実測ではない。思考トークンは effort=none の想定で加算していない。"
                 % (INPUT_TOKENS_PER_CHAR[0], INPUT_TOKENS_PER_CHAR[1],
                    OUTPUT_TOKENS_PER_QUESTION[0], OUTPUT_TOKENS_PER_QUESTION[1], JPY_PER_USD),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="第 2 回出現率の Batch 入力 JSONL を作る（API は呼ばない）")
    ap.add_argument("--questions", required=True, help="質問一覧 CSV（読み取りのみ）")
    ap.add_argument("--model", required=True, choices=sorted(BATCH_PRICE_USD_PER_MTOK))
    ap.add_argument("--effort", required=True, choices=ALLOWED_EFFORT, help="reasoning.effort（省略不可）")
    ap.add_argument("--max-output-tokens", type=int, default=DEFAULT_MAX_OUTPUT_TOKENS,
                    help="思考トークンを含む上限。既定は暫定値")
    ap.add_argument("--out-jsonl", required=True, help="出力 JSONL（既存なら中止）")
    ap.add_argument("--out-manifest", required=True, help="出力 manifest JSON（既存なら中止）")
    ap.add_argument("--dry-run", action="store_true", help="ファイルを書かず、検査と見積もりだけ表示")
    a = ap.parse_args(argv)

    if a.max_output_tokens < 1000:
        raise SystemExit("max_output_tokens が小さすぎます（10 位まで出ると切れる）")
    rows = read_questions(a.questions)
    if len(rows) > MAX_REQUESTS_PER_BATCH:
        raise SystemExit("1 バッチの上限（%d 件）を超えます。分割が必要です" % MAX_REQUESTS_PER_BATCH)

    lines = [json.dumps(build_request(r, a.model, a.effort, a.max_output_tokens), ensure_ascii=False,
                        separators=(",", ":")) for r in rows]
    payload = ("\n".join(lines) + "\n").encode("utf-8")
    if len(payload) > MAX_FILE_BYTES:
        raise SystemExit("ファイルが 200 MB を超えます。分割が必要です")

    est = estimate_cost(rows, a.model)
    manifest = {
        "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "script": os.path.basename(__file__),
        "api_called": False,
        "model": a.model, "reasoning_effort": a.effort, "max_output_tokens": a.max_output_tokens,
        "endpoint": "/v1/responses", "completion_window": "24h",
        "text_format": None, "sampling_args": None, "tools": None,
        "questions": len(rows),
        "source_questions_file": os.path.basename(a.questions),
        "source_questions_sha256": sha256_file(a.questions),
        "prompt_version": rows[0].get("prompt_version", ""),
        "jsonl_bytes": len(payload), "jsonl_sha256": hashlib.sha256(payload).hexdigest(),
        "price_usd_per_mtok_batch_in_out": list(BATCH_PRICE_USD_PER_MTOK[a.model]),
        "cost_estimate_not_for_approval": est,
        "note": "この manifest は承認ではない。Batch への送信は、社長の承認後に人間が行う。",
    }
    print(json.dumps({k: manifest[k] for k in (
        "model", "reasoning_effort", "max_output_tokens", "questions", "jsonl_bytes", "jsonl_sha256",
        "cost_estimate_not_for_approval")}, ensure_ascii=False, indent=2))
    if a.dry_run:
        print("dry-run: ファイルは書いていません")
        return 0
    for p in (a.out_jsonl, a.out_manifest):
        if os.path.exists(p):
            raise SystemExit("既に存在します（上書きしません）: %s" % p)
    with open(a.out_jsonl, "xb") as f:
        f.write(payload)
    with open(a.out_manifest, "x", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("書き込みました:", a.out_jsonl, a.out_manifest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
