#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第 2 回 出現率測定（ChatGPT）: 回答原文（Batch の結果ファイルなど）の保全の記録と検証。

【重要】API は呼ばない。API キーも扱わない。対象ファイルは読み取りのみ（開いて保存し直さない・移動しない・削除しない）。
        原文のコピーや取得そのものは、人間（社長または測定側）が行う。ここでは「何を、いつ、どの状態で保全したか」を記録し、
        後から変わっていないことを確かめる（判断ログ D-088: 回答原文を保存する）。

モード
  record : 保全フォルダ内のファイルの SHA-256・サイズ・行数を記録し、入力と結果の突き合わせ（欠け・重複・想定外の ID）と
           取得期限の目安を書いた記録（JSON と CSV）を作る。既存の記録は上書きしない。
  verify : 記録（JSON）と、いまのファイルを照合する。1 つでも違えば終了コード 1。

対象ファイル（役割 role）
  input     Batch に送った入力 JSONL（aiv_r2_make_batch_input.py の出力）
  manifest  その manifest（JSON）
  output    Batch の結果 JSONL（output_file）
  error     Batch のエラー JSONL（error_file。無ければ省略）
  batch     Batch の状態を保存した JSON（batches.retrieve の結果。任意）
取得期限: OpenAI の公式ガイドでは、出力・エラーファイルは既定で作成から 30 日後に期限切れ（output_expires_after で変更可）。
          batch の JSON に completed_at があれば、そこから 30 日後を「推定」として出す（実際の期限は要確認）。
          --output-expires-utc で、確認した期限を直接指定できる。
"""
import argparse
import csv
import hashlib
import json
import os
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone

ROLES = ("input", "manifest", "output", "error", "batch")
DEFAULT_EXPIRY_DAYS = 30


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def count_lines(path):
    n = 0
    with open(path, "rb") as f:
        for line in f:
            if line.strip():
                n += 1
    return n


def custom_ids(path):
    ids = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                ids.append(json.loads(line).get("custom_id", ""))
    return ids


def parse_utc(s):
    if s is None or s == "":
        return None
    if isinstance(s, (int, float)):
        return datetime.fromtimestamp(s, tz=timezone.utc)
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def file_entry(role, path):
    return {"role": role, "name": os.path.basename(path), "bytes": os.path.getsize(path),
            "sha256": sha256_file(path), "lines": count_lines(path) if role in ("input", "output", "error") else None}


def expiry_info(batch_path, manual, now):
    info = {"expires_utc": None, "basis": "未確認", "days_left": None}
    if manual:
        exp = parse_utc(manual)
        info.update(expires_utc=exp.strftime("%Y-%m-%dT%H:%M:%SZ"), basis="指定（確認した期限）")
    elif batch_path:
        with open(batch_path, encoding="utf-8") as f:
            b = json.load(f)
        done = parse_utc(b.get("completed_at"))
        if done:
            exp = done + timedelta(days=DEFAULT_EXPIRY_DAYS)
            info.update(expires_utc=exp.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        basis="推定（completed_at から 30 日。既定の期限。output_expires_after を変えていれば異なる）")
    if info["expires_utc"]:
        info["days_left"] = (parse_utc(info["expires_utc"]) - now).days
    return info


def do_record(a):
    now = datetime.now(timezone.utc)
    paths = {"input": a.input, "manifest": a.manifest, "output": a.output, "error": a.error, "batch": a.batch}
    entries, problems = [], []
    for role in ROLES:
        p = paths[role]
        if not p:
            if role in ("input", "output"):
                raise SystemExit("--%s は必須です" % role)
            continue
        if not os.path.isfile(p):
            raise SystemExit("ファイルがありません: %s" % p)
        entries.append(file_entry(role, p))

    in_ids = custom_ids(a.input)
    out_ids = custom_ids(a.output)
    err_ids = custom_ids(a.error) if a.error else []
    got = Counter(out_ids) + Counter(err_ids)
    in_set = set(in_ids)
    missing = sorted(in_set - set(got))
    unexpected = sorted(set(got) - in_set)
    dups = sorted(k for k, v in got.items() if v > 1)
    in_dups = sorted(k for k, v in Counter(in_ids).items() if v > 1)
    if missing:
        problems.append("結果にもエラーにも無い custom_id: %d 件" % len(missing))
    if unexpected:
        problems.append("入力に無い custom_id: %d 件" % len(unexpected))
    if dups:
        problems.append("結果・エラーで重複する custom_id: %d 件" % len(dups))
    if in_dups:
        problems.append("入力で重複する custom_id: %d 件" % len(in_dups))

    manifest_sha_ok = None
    if a.manifest:
        with open(a.manifest, encoding="utf-8") as f:
            man = json.load(f)
        in_entry = [e for e in entries if e["role"] == "input"][0]
        manifest_sha_ok = (man.get("jsonl_sha256") == in_entry["sha256"])
        if not manifest_sha_ok:
            problems.append("manifest の jsonl_sha256 と入力ファイルの SHA が一致しない")

    exp = expiry_info(a.batch, a.output_expires_utc, now)
    record = {
        "created_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "script": os.path.basename(__file__),
        "tag": a.tag, "api_called": False,
        "files": entries,
        "counts": {"input_requests": len(in_ids), "output_lines": len(out_ids), "error_lines": len(err_ids),
                   "missing_custom_ids": len(missing), "unexpected_custom_ids": len(unexpected),
                   "duplicate_custom_ids_in_results": len(dups), "duplicate_custom_ids_in_input": len(in_dups)},
        "missing_custom_ids_sample": missing[:20], "unexpected_custom_ids_sample": unexpected[:20],
        "manifest_matches_input_sha": manifest_sha_ok,
        "output_expiry": exp,
        "problems": problems,
        "next_steps": ["原文のコピーを、別の場所（別のドライブなど。場所は社長が決める）にも保存し、verify で SHA の一致を確認する",
                       "Windows の読み取り専用属性を付ける（手順書を参照）。付けても SHA は変わらない",
                       "期限の 7 日前までに、保全が済んでいることを確認する"],
        "note": "この記録は保全の記録であり、承認ではない。原文は開いて保存し直さない。",
    }
    base = os.path.join(a.out_dir, "r2_preservation_%s" % a.tag)
    pj, pc = base + ".json", base + ".csv"
    os.makedirs(a.out_dir, exist_ok=True)
    for p in (pj, pc):
        if os.path.exists(p):
            raise SystemExit("既に存在します（上書きしません）: %s" % p)
    with open(pj, "x", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
        f.write("\n")
    with open(pc, "x", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["role", "name", "bytes", "sha256", "lines"])
        w.writeheader()
        w.writerows(entries)
    print(json.dumps({k: record[k] for k in ("tag", "counts", "output_expiry", "problems")}, ensure_ascii=False, indent=2))
    return 1 if problems else 0


def do_verify(a):
    with open(a.record, encoding="utf-8") as f:
        rec = json.load(f)
    bad = []
    for e in rec["files"]:
        p = os.path.join(a.dir, e["name"])
        if not os.path.isfile(p):
            bad.append("%s: ファイルがありません" % e["name"])
            continue
        if os.path.getsize(p) != e["bytes"]:
            bad.append("%s: サイズが違います（記録 %d・現在 %d）" % (e["name"], e["bytes"], os.path.getsize(p)))
        elif sha256_file(p) != e["sha256"]:
            bad.append("%s: SHA-256 が違います" % e["name"])
    exp = rec.get("output_expiry", {})
    left = None
    if exp.get("expires_utc"):
        left = (parse_utc(exp["expires_utc"]) - datetime.now(timezone.utc)).days
    print(json.dumps({"verified_files": len(rec["files"]), "mismatches": bad,
                      "days_until_expiry_now": left, "result": "FAIL" if bad else "PASS"}, ensure_ascii=False, indent=2))
    return 1 if bad else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="第 2 回出現率の回答原文の保全の記録と検証（API は呼ばない）")
    sub = ap.add_subparsers(dest="mode", required=True)
    r = sub.add_parser("record")
    r.add_argument("--tag", required=True)
    r.add_argument("--input", required=True)
    r.add_argument("--manifest")
    r.add_argument("--output", required=True)
    r.add_argument("--error")
    r.add_argument("--batch")
    r.add_argument("--output-expires-utc", help="確認した期限（例 2027-01-05T00:00:00Z）")
    r.add_argument("--out-dir", required=True)
    v = sub.add_parser("verify")
    v.add_argument("--record", required=True)
    v.add_argument("--dir", required=True, help="照合するファイルがあるフォルダ（コピー先でもよい）")
    a = ap.parse_args(argv)
    return do_record(a) if a.mode == "record" else do_verify(a)


if __name__ == "__main__":
    sys.exit(main())
