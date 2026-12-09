#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第 2 回 出現率測定（ChatGPT）: 回答の自治体名を、第 1 回の自治体マスター（Mart v2.4 の SQLite）に照合する。

【重要】API は呼ばない。マスター（SQLite）は mode=ro で開き、変更しない。入力 CSV は読み取りのみ。

入力  : aiv_r2_parse_results.py の行表（r2_rows_*.csv）、質問一覧 CSV（expected_prefectures を使う）、マスター SQLite。
出力  : 照合結果の行表（r2_match_*.csv）、集計（JSON）、範囲外の報告（r2_out_of_scope_*.csv。あるときだけ）。

■ 基本方針（社長の指示 2026-12-01。判断ログ D-119）
  「自治体が誤った都道府県に分類されることはあってはならない」。
  → 同名の自治体が複数の県にあるとき、**根拠なしに 1 つへ割り当てない**。
    割り当てる根拠は、(a) 全国でその名前が 1 つだけ、(b) 回答の自治体欄に県名が付いている
    （「富山県朝日町」「朝日町（富山県）」）のどちらかだけ。
  → 例外（社長の回答 2026-12-03。判断ログ D-141）: **都道府県の質問**（area_layer が prefecture）で、県名のない同名自治体のうち
    質問の県に属する候補が 1 つだけのときは、その候補に割り当てる（flags に assigned_by_question_prefecture）。
    地方ブロック・全国の質問では、この例外を使わない（ambiguous_name のまま）。
    注意: AI が別の県の同名自治体を指していた場合でも、この割り当てでは検出できない。flags で後から監査できる。
  → 割り当てられないものは ambiguous_name として、候補一覧つきで別枠に記録する（集計には入れない）。
  → 広域資源（スポット）が複数の自治体にまたがることは許容する。この照合は自治体欄だけを見る。

■ 区分（match_status）
  matched                 名前が一意、または県名の根拠で 1 つに決まった（municipality_id を付ける）
  ambiguous_name          同名の候補が複数で、根拠がない（候補を記録。割り当てない）
  ward_of_designated_city 政令市の区（「京都市東山区」など）。マスターに区の行は無い。親の市の ID を参考に付けるが、割り当てない
  aggregate_reference     「東京 23 区」のように複数の区を指す表記。個別の区へ振り分けない
  prefecture_name         都道府県名だけが書かれている
  reference_only          参考のみの自治体（北方領土の 6 村）
  unmatched               マスターに一致しない（旧名・表記ゆれ・地名・温泉名など。別名の表は無い）
  out_of_scope_region     質問の地域の範囲外（**停止の対象**。D-105・D-108）
■ 停止（D-105・D-108）
  範囲外の行が 1 件でもあれば、結果は書くが終了コード 2 で終わり、範囲外の報告（r2_out_of_scope_*.csv）を出す。
  範囲外は、割り当てた自治体が範囲外、または同名の候補がすべて範囲外のとき。
  同名の候補の一部が範囲内なら、範囲外とは断定できないので停止しない（ambiguous_name）。
  停止後の再開の条件は社長が決める。ここでは集計・Mart・Gate への書き出しはしない。
"""
import argparse
import csv
import hashlib
import json
import os
import re
import sqlite3
import sys
import unicodedata
from collections import Counter, defaultdict

AGG_RE = re.compile(r"^(東京都?)?(特別区)?(23|２３|二十三)区(部)?$")
WARD_RE = re.compile(r"^(.+?市)(.+区)$")
PAREN_RE = re.compile(r"[（(]([^）)]*)[）)]")


def norm(s):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s or ""))


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class Master:
    def __init__(self, path):
        self.path = path
        con = sqlite3.connect("file:%s?mode=ro" % path.replace("\\", "/"), uri=True)
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "select municipality_id, official_municipality_code, municipality_name, municipality_type, "
            "prefecture_code, prefecture_name, region_block_id, reference_only_flag, special_ward_flag "
            "from appearance_municipality").fetchall()
        con.close()
        self.rows = [dict(r) for r in rows]
        self.by_name = defaultdict(list)
        for r in self.rows:
            self.by_name[norm(r["municipality_name"])].append(r)
        self.pref_names = sorted({r["prefecture_name"] for r in self.rows}, key=len, reverse=True)
        self.pref_norm = {norm(p): p for p in self.pref_names}
        self.city_names = {norm(r["municipality_name"]) for r in self.rows if r["municipality_type"] == "市"}


def split_hint(master, raw):
    """自治体欄から、県名の根拠（前置・括弧）を取り出す。戻り値: (名前, 県名または None, flags)"""
    flags = []
    t = norm(raw)
    hint = None
    for m in PAREN_RE.finditer(t):
        inner = m.group(1)
        for pn in master.pref_names:
            if norm(pn) in inner:
                hint = pn
                break
        if hint:
            break
    t = PAREN_RE.sub("", t)
    for pn in master.pref_names:
        np_ = norm(pn)
        if t.startswith(np_) and len(t) > len(np_):
            if hint and hint != pn:
                flags.append("hint_conflict_prefix_vs_paren")
            hint = hint or pn
            t = t[len(np_):]
            break
    return t, hint, flags


def classify(master, raw, scope_prefs, allow_question_prefecture=False):
    """1 つの自治体欄を分類する。戻り値は dict。"""
    out = {"match_status": "", "municipality_id": "", "official_code": "", "prefecture_name": "",
           "candidate_count": "", "candidate_ids": "", "in_scope": "", "name_normalized": "",
           "prefecture_hint": "", "parent_city_id": "", "flags": []}
    name, hint, fl = split_hint(master, raw)
    out["flags"] += fl
    out["name_normalized"] = name
    out["prefecture_hint"] = hint or ""
    if not name:
        out["match_status"] = "unmatched"
        out["flags"].append("empty_name")
        return out
    if AGG_RE.match(name):
        out["match_status"] = "aggregate_reference"
        return out
    if name in master.pref_norm and not hint:
        out["match_status"] = "prefecture_name"
        return out
    cands = list(master.by_name.get(name, []))
    if not cands:
        m = WARD_RE.match(name)
        if m and m.group(1) in master.city_names:
            out["match_status"] = "ward_of_designated_city"
            parents = [c for c in master.by_name[m.group(1)] if c["municipality_type"] == "市"]
            if hint:
                parents = [c for c in parents if c["prefecture_name"] == hint] or parents
            if len(parents) == 1:
                out["parent_city_id"] = parents[0]["municipality_id"]
            return out
        out["match_status"] = "unmatched"
        return out
    # 参考のみ（北方領土の村）を候補から外す。残らなければ reference_only
    real = [c for c in cands if not c["reference_only_flag"]]
    if not real:
        out["match_status"] = "reference_only"
        out["candidate_ids"] = "|".join(c["municipality_id"] for c in cands)
        return out
    if len(real) != len(cands):
        out["flags"].append("reference_only_candidate_dropped")
    cands = real
    if hint:
        filtered = [c for c in cands if c["prefecture_name"] == hint]
        if not filtered:
            out["match_status"] = "unmatched"
            out["flags"].append("hint_conflict_name_not_in_hinted_prefecture")
            out["candidate_ids"] = "|".join(c["municipality_id"] for c in cands)
            return out
        cands = filtered
    out["candidate_count"] = len(cands)
    out["candidate_ids"] = "|".join(c["municipality_id"] for c in cands)
    in_scope = [c for c in cands if c["prefecture_name"] in scope_prefs]
    if len(cands) == 1:
        c = cands[0]
        out.update(match_status="matched", municipality_id=c["municipality_id"],
                   official_code=c["official_municipality_code"], prefecture_name=c["prefecture_name"])
        out["in_scope"] = 1 if c["prefecture_name"] in scope_prefs else 0
        if not out["in_scope"]:
            out["match_status"] = "out_of_scope_region"
        return out
    # 同名で複数: 根拠が無いので割り当てない
    out["prefecture_name"] = "|".join(sorted({c["prefecture_name"] for c in cands}))
    if not in_scope:
        out["match_status"] = "out_of_scope_region"
        out["in_scope"] = 0
        out["flags"].append("all_same_name_candidates_out_of_scope")
    elif allow_question_prefecture and not hint and len(in_scope) == 1:
        c = in_scope[0]
        out.update(match_status="matched", municipality_id=c["municipality_id"],
                   official_code=c["official_municipality_code"], prefecture_name=c["prefecture_name"],
                   in_scope=1)
        out["flags"].append("assigned_by_question_prefecture")
        out["flags"].append("same_name_candidates=%d" % len(cands))
    else:
        out["match_status"] = "ambiguous_name"
        out["in_scope"] = ""
        out["flags"].append("candidates_in_scope=%d" % len(in_scope))
    return out


def load_scope(questions_path):
    scope = {}
    with open(questions_path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            exp = (r.get("expected_prefectures") or "").strip()
            scope[r["question_id"].strip()] = {
                "prefs": set(p for p in exp.split("|") if p),
                "area_id": r.get("area_id", ""), "area_layer": r.get("area_layer", ""),
                "area_name": r.get("area_name", "")}
    return scope


def run(master, rows, scope):
    out_rows, per_q_ids = [], defaultdict(list)
    for r in rows:
        qid = r["question_id"]
        sc = scope.get(qid)
        res = {"question_id": qid, "rank": r["rank"], "municipality_raw": r["municipality_raw"],
               "area_id": "", "area_layer": ""}
        if sc is None:
            res.update(classify(master, r["municipality_raw"], set()))
            res["match_status"] = "question_not_in_list"
            res["flags"].append("question_id_not_in_question_list")
        else:
            res["area_id"], res["area_layer"] = sc["area_id"], sc["area_layer"]
            res.update(classify(master, r["municipality_raw"], sc["prefs"],
                                allow_question_prefecture=(sc["area_layer"] == "prefecture")))
        # 参考: 曖昧なときだけ、スポット・理由に出る県名を記録（割り当てには使わない）
        text = norm((r.get("spots_raw") or "") + (r.get("reason_raw") or ""))
        hints = []
        if res["match_status"] in ("ambiguous_name", "out_of_scope_region") and res["candidate_ids"]:
            for p in sorted(set(res["prefecture_name"].split("|"))):
                if p and norm(p) in text:
                    hints.append(p)
        res["text_prefecture_hints_not_used"] = "|".join(hints)
        if res["match_status"] == "matched":
            per_q_ids[qid].append(res["municipality_id"])
        out_rows.append(res)
    dup = {q: [i for i, c in Counter(ids).items() if c > 1] for q, ids in per_q_ids.items()}
    dup = {q: v for q, v in dup.items() if v}
    for res in out_rows:
        res["flags"] = list(res["flags"])
        if res["match_status"] == "matched" and res["municipality_id"] in dup.get(res["question_id"], []):
            res["flags"].append("duplicate_municipality_id_in_response")
        res["flags"] = ";".join(res["flags"])
    return out_rows


FIELDS = ["question_id", "rank", "area_id", "area_layer", "municipality_raw", "name_normalized",
          "prefecture_hint", "match_status", "municipality_id", "official_code", "prefecture_name",
          "candidate_count", "candidate_ids", "in_scope", "parent_city_id",
          "text_prefecture_hints_not_used", "flags"]


def write_csv(path, rows, fields):
    if os.path.exists(path):
        raise SystemExit("既に存在します（上書きしません）: %s" % path)
    with open(path, "x", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def main(argv=None):
    ap = argparse.ArgumentParser(description="第 2 回出現率の自治体照合と範囲外の停止（API は呼ばない）")
    ap.add_argument("--rows", required=True, help="aiv_r2_parse_results.py の行表 CSV（読み取りのみ）")
    ap.add_argument("--questions", required=True, help="質問一覧 CSV（expected_prefectures を使う）")
    ap.add_argument("--master", required=True, help="Mart v2.4 の SQLite（mode=ro で開く）")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--tag", required=True)
    a = ap.parse_args(argv)

    master = Master(a.master)
    scope = load_scope(a.questions)
    with open(a.rows, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    res = run(master, rows, scope)

    cnt = Counter(r["match_status"] for r in res)
    by_layer = defaultdict(Counter)
    for r in res:
        by_layer[r["area_layer"] or "?"][r["match_status"]] += 1
    top_unmatched = Counter(r["name_normalized"] for r in res if r["match_status"] == "unmatched").most_common(30)
    top_ambiguous = Counter(r["name_normalized"] for r in res if r["match_status"] == "ambiguous_name").most_common(30)
    oos = [r for r in res if r["match_status"] == "out_of_scope_region"]
    summ = {
        "rows": len(res), "status_counts": dict(cnt),
        "status_counts_by_area_layer": {k: dict(v) for k, v in by_layer.items()},
        "out_of_scope_rows": len(oos), "stopped": bool(oos),
        "top_unmatched_names": top_unmatched, "top_ambiguous_names": top_ambiguous,
        "master_file": os.path.basename(a.master), "master_sha256": sha256_file(a.master),
        "master_rows": len(master.rows),
        "rows_file_sha256": sha256_file(a.rows), "questions_file_sha256": sha256_file(a.questions),
        "rule": "同名の自治体は、県名の根拠（自治体欄の県名）または全国で一意のときだけ割り当てる（D-119）。例外: 都道府県の質問で、質問の県の候補が 1 つだけなら割り当てる（D-141。flags=assigned_by_question_prefecture）。",
        "stop_note": "範囲外が 1 件でもあれば停止（終了コード 2）。集計・Mart・Gate への書き出しはしない。再開の条件は社長が決める（D-105・D-108）。",
        "scope_note": "照合は自治体欄のみ。スポットの複数自治体への所属は許容（広域資源）。別名・旧名の表は無く、未一致として記録する。",
    }
    os.makedirs(a.out_dir, exist_ok=True)
    p1 = os.path.join(a.out_dir, "r2_match_%s.csv" % a.tag)
    p2 = os.path.join(a.out_dir, "r2_match_summary_%s.json" % a.tag)
    p3 = os.path.join(a.out_dir, "r2_out_of_scope_%s.csv" % a.tag)
    for p in (p1, p2) + ((p3,) if oos else ()):
        if os.path.exists(p):
            raise SystemExit("既に存在します（上書きしません）: %s" % p)
    write_csv(p1, res, FIELDS)
    if oos:
        write_csv(p3, oos, FIELDS)
    with open(p2, "x", encoding="utf-8") as f:
        json.dump(summ, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(json.dumps(summ, ensure_ascii=False, indent=2))
    if oos:
        print("停止: 質問の地域の範囲外の自治体が %d 件あります。報告: %s" % (len(oos), p3), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
