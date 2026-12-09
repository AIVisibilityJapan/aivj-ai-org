"""第 2 回出現率: 最終データの理由欄の「条件への不一致の自己申告」の検査（判断ログ D-276）。

理由欄を文ごとに分け、「ありません」「確認できない」「限られ」「ものの」「少ない」「ない」などを含む文を、
条件への不一致を述べる文とみなす。山岳・スキー・スノーボードの質問では、スキー・スノーボードに触れて
その不在を述べる文を別に数える。質問ごとに次の分類をつける（除外の基準ではなく、報告書の留意点。D-277）。
  A 春の山岳でスキー施設なしの記述のみ（社長確認済み・許容）
  B 夏・秋の山岳で同様（春と同様か要確認）
  C 冬の山岳で同様（要確認）
  D 6 割以上の順位が不一致を述べる
  E 2 順位以上、6 割未満
  F 1 順位のみ
簡易の語句検査であり、誤検出と見落としがある。判断ログの D-276（640 問）の検査コードはファイルに残っておらず、
このスクリプトは記述から書き直したもの。順位単位で当時の一覧と約 95% 一致する（--compare で確認できる）。
入力は読み取りのみ。出力先に同名のファイルがあれば上書きせず止まる。
"""
import argparse
import collections
import csv
import os
import re
import sqlite3
import sys

SKI = re.compile(r"スキー|スノーボード|スノボ|ゲレンデ")
# 不一致を述べる語句。BENIGN（「無理のない」など、不一致ではない言い回し）を先に取り除いてから探す。
BASE = re.compile(r"ありません|確認できない|限られ|ものの|少ない|ない")
BENIGN = re.compile(
    r"つない|異国|向かない季節|伴わない|しない家族|いない子|でない夏|気負わない|雪のない|ないで|"
    r"無理のない|無理のなく|欠かせない|気取らない|泳がない|事欠かない|無理がない|困らない|迷わない|"
    r"飽きない|かからない|雪がない|歩かない|混まない|疲れない|負担にならない|心配がない|問題ない|"
    r"すぎない|から離れない|変わらない|かかわらず|関わらない|逃さない|外さない|損なわない|欠かさない|"
    r"主目的にしない|問わない|偏らない|海のない|慣れない|及ばない"
)
SEASON_CLASS = {"春": "A", "夏": "B", "秋": "B", "冬": "C"}
LABEL = {
    "A": "A 春の山岳でスキー施設なしの記述のみ（社長確認済み・許容）",
    "B": "B 夏・秋の山岳でスキー施設なしの記述のみ（春と同様か要確認）",
    "C": "C 冬の山岳でスキー施設なしの記述のみ（要確認）",
    "D": "D 過半の順位（6割以上）が条件への不一致を述べる",
    "E": "E 2順位以上、6割未満が条件への不一致を述べる",
    "F": "F 1順位のみ条件への不一致を述べる",
}
SKI_NOTE = "（山岳でスキー施設なしの記述も含む）"
MOUNTAIN = "PUR_08"
OUT_COLS = ["question_id", "都道府県", "季節", "目的", "旅行者", "旅程", "採用元", "件数",
            "スキー施設なし順位数", "その他不一致順位数", "その他不一致順位", "分類", "例"]


def split_sentences(text):
    return [s for s in re.split(r"[。！？\n]", text or "") if s.strip()]


def is_mismatch(sentence):
    return bool(BASE.search(BENIGN.sub("", sentence)))


def rank_flags(reason, mountain):
    """順位ごとの (スキー施設なしの記述, その他の不一致の記述, 不一致の文)。"""
    ski = other = False
    hits = []
    for s in split_sentences(reason):
        if not is_mismatch(s):
            continue
        if mountain and SKI.search(s):
            ski = True
        else:
            other = True
        hits.append(s)
    return ski, other, hits


def classify(n_ranks, ski_ranks, other_ranks, season, mountain):
    """質問 1 問の分類（None は該当なし）。(分類の文字, ラベル) を返す。"""
    if not ski_ranks and not other_ranks:
        return None
    if not other_ranks:
        c = SEASON_CLASS.get(season, "C") if mountain else "F"
        return c, LABEL[c]
    ratio = len(other_ranks) / max(n_ranks, 1)
    c = "D" if ratio >= 0.6 else ("E" if len(other_ranks) >= 2 else "F")
    return c, LABEL[c] + (SKI_NOTE if ski_ranks else "")


def scan(answers, questions, attempts=None):
    """answers: {qid: {rank: (municipality_raw, reason)}}、questions: {qid: 質問一覧の行}。"""
    attempts = attempts or {}
    rows = []
    for q in sorted(answers):
        info = questions[q]
        mountain = info["purpose_id"] == MOUNTAIN
        ski_r, oth_r, ex = [], [], None
        for k in sorted(answers[q]):
            muni, reason = answers[q][k]
            ski, other, hits = rank_flags(reason, mountain)
            if ski:
                ski_r.append(k)
            if other:
                oth_r.append(k)
                if ex is None:
                    ex = f"{k}位{muni}: {reason}"
        cl = classify(len(answers[q]), ski_r, oth_r, info["season_name"], mountain)
        if cl is None:
            continue
        rows.append({
            "question_id": q, "都道府県": info["area_name"], "季節": info["season_name"],
            "目的": info["purpose_name_r2"], "旅行者": info["traveler_wording"],
            "旅程": info["itinerary_name"], "採用元": attempts.get(q, ""),
            "件数": len(answers[q]), "スキー施設なし順位数": len(ski_r),
            "その他不一致順位数": len(oth_r), "その他不一致順位": " ".join(map(str, oth_r)),
            "分類": cl[1], "例": ex or "",
        })
    return rows


def load_answers(mart):
    con = sqlite3.connect(f"file:{mart}?mode=ro", uri=True)
    try:
        ans = collections.defaultdict(dict)
        att = {}
        for q, k, muni, reason, src in con.execute(
                "select question_id,candidate_rank,municipality_raw,reason_raw,source_attempt from r2_answer_row"):
            ans[q][int(k)] = (muni, reason)
            att[q] = src
    finally:
        con.close()
    return dict(ans), att


def compare(rows, review_path):
    """当時の一覧（D-276）との一致を数える（問単位と、その他の不一致順位の順位単位）。"""
    with open(review_path, encoding="utf-8-sig", newline="") as f:
        old = {r["question_id"]: r for r in csv.DictReader(f)}
    new = {r["question_id"]: r for r in rows}
    both = set(old) & set(new)
    cls = lambda r: r["分類"][0]
    same_cls = sum(1 for q in both if cls(old[q]) == cls(new[q]))
    ranks = lambda r: set(r["その他不一致順位"].split())
    tp = sum(len(ranks(old[q]) & ranks(new[q])) for q in both)
    fp = sum(len(ranks(new[q]) - ranks(old[q])) for q in both) + sum(len(ranks(new[q])) for q in set(new) - set(old))
    fn = sum(len(ranks(old[q]) - ranks(new[q])) for q in both) + sum(len(ranks(old[q])) for q in set(old) - set(new))
    return {
        "当時の問数": len(old), "今回の問数": len(new), "両方にある問": len(both),
        "当時だけ": len(set(old) - set(new)), "今回だけ": len(set(new) - set(old)),
        "分類が同じ問": same_cls,
        "順位単位の一致": tp, "順位単位の過検出": fp, "順位単位の見落とし": fn,
        "当時の分類別": dict(sorted(collections.Counter(cls(r) for r in old.values()).items())),
        "今回の分類別": dict(sorted(collections.Counter(cls(r) for r in new.values()).items())),
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--mart", required=True, help="第 2 回 Mart の SQLite（r2_answer_row を読む）")
    p.add_argument("--questions", required=True, help="質問一覧 CSV（ai_execution_list_r2_*.csv 形式）")
    p.add_argument("--out", required=True, help="出力 CSV（既存なら止まる）")
    p.add_argument("--compare", help="当時の一覧 CSV（r2_final_content_review_*.csv）。あれば一致を表示")
    a = p.parse_args(argv)
    if os.path.exists(a.out):
        sys.exit(f"出力先が既にある: {a.out}")
    with open(a.questions, encoding="utf-8-sig", newline="") as f:
        questions = {r["question_id"]: r for r in csv.DictReader(f)}
    answers, attempts = load_answers(a.mart)
    rows = scan(answers, questions, attempts)
    with open(a.out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=OUT_COLS)
        w.writeheader()
        w.writerows(rows)
    cnt = collections.Counter(r["分類"][0] for r in rows)
    print("検査:", len(answers), "問 / 該当", len(rows), "問", dict(sorted(cnt.items())))
    if a.compare:
        for k, v in compare(rows, a.compare).items():
            print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
