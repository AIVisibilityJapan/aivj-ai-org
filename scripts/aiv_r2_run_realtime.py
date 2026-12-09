#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第 2 回 出現率測定（ChatGPT）: Batch 入力 JSONL を、リアルタイムの Responses API で 1 件ずつ実行する。

【重要】費用が発生する。社長の承認後に、人間が実行する。--yes を付けないと API を呼ばない（確認だけ行う）。
API キーは環境変数 OPENAI_API_KEY から読む。画面・ログ・ファイルに出さない。Claude は実行しない・キーを扱わない。
標準料金は Batch の 2 倍（gpt-6-luna: 入力 $0.10・出力 $0.50 / 100 万トークン。公式ページの読み取り値。請求画面で照合する）。

入力  : aiv_r2_make_batch_input.py が作った JSONL（読み取りのみ）。各行は {custom_id, method, url, body}。
出力  : Batch の output と同じ形の JSONL（{id, custom_id, response:{status_code, request_id, body}, error}）。
        aiv_r2_preserve_raw.py・aiv_r2_parse_results.py・aiv_r2_match_municipalities.py がそのまま読める。
        失敗した件は <出力>.errors.jsonl に記録（結果の JSONL には入れない）。
        既存の出力ファイルは上書きしない。途中から再開するときは --resume（出力済みの custom_id を飛ばして追記する）。
停止  : 認証エラー（401/403）・課金上限（insufficient_quota・billing_hard_limit_reached など）を受けたら、直ちに全体を止める。
        429（レート制限）・5xx は、待って最大 3 回まで再試行する。
"""
import argparse
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

BASE_URL = "https://api.openai.com"
FATAL_MARKERS = ("insufficient_quota", "billing_hard_limit", "billing", "invalid_api_key", "account_deactivated")
PRICE_STD = {"gpt-6-luna": (0.10, 0.50), "gpt-6.1-terra": (1.00, 5.00)}  # USD / 100 万トークン（標準。Batch の 2 倍）


SECRET_RE = re.compile(r"sk-[A-Za-z0-9_\-]{8,}")


def scrub(text, key=""):
    """エラー文に API キーが入っていても、記録・表示する前に伏せる。"""
    text = str(text)
    if key:
        text = text.replace(key, "***")
    return SECRET_RE.sub("sk-***", text)


class Stop(Exception):
    pass


def read_requests(path):
    reqs, seen = [], set()
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            cid = d.get("custom_id")
            if not cid or cid in seen:
                raise SystemExit("custom_id が空または重複: 行 %d" % n)
            if d.get("method") != "POST" or d.get("url") != "/v1/responses":
                raise SystemExit("想定外の method/url: 行 %d" % n)
            seen.add(cid)
            reqs.append(d)
    return reqs


def done_ids(path):
    ids = set()
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    ids.add(json.loads(line)["custom_id"])
    return ids


def call_api(base_url, key, body, timeout):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    rq = urllib.request.Request(base_url + "/v1/responses", data=data, method="POST",
                                headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    with urllib.request.urlopen(rq, timeout=timeout) as r:
        return r.status, r.headers.get("x-request-id", ""), json.loads(r.read().decode("utf-8"))


def is_fatal(code, text):
    low = text.lower()
    return code in (401, 403) or any(m in low for m in FATAL_MARKERS)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--limit", type=int, default=0, help="先頭から N 件だけ実行（0 は全件）")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--resume", action="store_true", help="出力済みの custom_id を飛ばして追記する")
    ap.add_argument("--yes", action="store_true", help="確認済み。付けないと API を呼ばない")
    ap.add_argument("--base-url", default=BASE_URL, help="試験用。通常は指定しない")
    a = ap.parse_args(argv)

    reqs = read_requests(a.input)
    if a.limit:
        reqs = reqs[:a.limit]
    models = {r["body"].get("model") for r in reqs}
    efforts = {(r["body"].get("reasoning") or {}).get("effort") for r in reqs}
    if os.path.exists(a.output) and not a.resume:
        raise SystemExit("出力が既にあります（上書きしません）: " + a.output + "。再開は --resume")
    skip = done_ids(a.output) if a.resume else set()
    todo = [r for r in reqs if r["custom_id"] not in skip]
    print("入力 %d 件 / 実行対象 %d 件 / モデル %s / effort %s / 同時実行 %d" %
          (len(reqs), len(todo), sorted(map(str, models)), sorted(map(str, efforts)), a.concurrency))
    for m in models:
        if m not in PRICE_STD:
            print("警告: 単価表にないモデル:", m)
    if not a.yes:
        print("--yes がないため、API は呼びません（確認のみ）。")
        return 0
    key = os.environ.get("OPENAI_API_KEY", "").strip()  # 末尾の改行・空白は除く
    if not key:
        raise SystemExit("環境変数 OPENAI_API_KEY が未設定です（キーは表示しません）")
    if not key.isascii() or any(c.isspace() for c in key):
        raise SystemExit("OPENAI_API_KEY に日本語・空白・改行が含まれています。キーだけを入れ直してください（キーは表示しません）")

    lock = threading.Lock()
    stop = threading.Event()
    stats = {"ok": 0, "fail": 0, "in": 0, "out": 0}
    err_path = a.output + ".errors.jsonl"
    fout = open(a.output, "a" if a.resume else "x", encoding="utf-8", newline="\n")
    ferr = open(err_path, "a", encoding="utf-8", newline="\n")

    def work(r):
        if stop.is_set():
            return
        cid = r["custom_id"]
        last = None
        for attempt in range(4):
            if stop.is_set():
                return
            try:
                code, rid, body = call_api(a.base_url, key, r["body"], a.timeout)
                line = {"id": "resp_line_" + cid, "custom_id": cid,
                        "response": {"status_code": code, "request_id": rid, "body": body}, "error": None}
                u = body.get("usage") or {}
                with lock:
                    fout.write(json.dumps(line, ensure_ascii=False) + "\n")
                    fout.flush()
                    stats["ok"] += 1
                    stats["in"] += u.get("input_tokens", 0)
                    stats["out"] += u.get("output_tokens", 0)
                    if stats["ok"] % 100 == 0:
                        print("完了 %d / 失敗 %d" % (stats["ok"], stats["fail"]), flush=True)
                return
            except urllib.error.HTTPError as e:
                text = scrub(e.read().decode("utf-8", "replace")[:500], key)
                last = {"status_code": e.code, "body": text}
                if is_fatal(e.code, text):
                    with lock:
                        ferr.write(json.dumps({"custom_id": cid, "fatal": True, **last}, ensure_ascii=False) + "\n")
                        ferr.flush()
                    print("致命的なエラー（%s）。全体を止めます: %s" % (e.code, text[:200]))
                    stop.set()
                    return
                if e.code in (429, 500, 502, 503, 504) and attempt < 3:
                    time.sleep(5 * (attempt + 1) ** 2)
                    continue
                break
            except Exception as e:  # ネットワーク・タイムアウトなど
                last = {"status_code": None, "body": scrub(e, key)[:300]}
                if attempt < 3:
                    time.sleep(5 * (attempt + 1))
                    continue
        with lock:
            stats["fail"] += 1
            ferr.write(json.dumps({"custom_id": cid, "fatal": False, **(last or {})}, ensure_ascii=False) + "\n")
            ferr.flush()

    try:
        with ThreadPoolExecutor(max_workers=max(1, a.concurrency)) as ex:
            list(ex.map(work, todo))
    finally:
        fout.close()
        ferr.close()
    price = PRICE_STD.get(next(iter(models)), (0, 0)) if len(models) == 1 else (0, 0)
    usd = (stats["in"] * price[0] + stats["out"] * price[1]) / 1e6
    print("終了: 成功 %d / 失敗 %d / 入力 %d・出力 %d トークン / 標準料金の目安 約 %.4f ドル（約 %.1f 円。要・請求画面との照合）" %
          (stats["ok"], stats["fail"], stats["in"], stats["out"], usd, usd * 160))
    return 2 if (stop.is_set() or stats["fail"]) else 0


if __name__ == "__main__":
    sys.exit(main())
