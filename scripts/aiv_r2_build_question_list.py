#!/usr/bin/env python3
"""第2回 出現率（ChatGPT）の質問一覧を作る。API は呼ばない。

入力: 第1回の質問一覧 ai_execution_list_v3.csv（読み取りのみ。変更・移動しない）
出力: 第2回の質問一覧（全件）と、試行用の一覧。第1回のファイルには手を入れない。

質問文の根拠: 判断ログ D-096（質問の形）・D-100（自治体の単位の文）・D-109/D-110/D-111（地方ブロック・全国の言い回し）・D-142（自治体名に都道府県名を付けさせる。例は付けない）・D-146（対象地域外の自治体を挙げさせない。入れ直しの指示は付けない。注記を書かせない）。
ファイル名・置き場所は暫定（社長の確認待ち）。
"""
import argparse
import csv
import hashlib
import random
import sys
from collections import OrderedDict

PROMPT_VERSION = "AIV_APPEARANCE_CHATGPT_R2_MUNICIPALITY_TOP10_V3_2026-12-03_DRAFT"

# D-100 の追加文（「各順位に自治体を1つ挙げ、同じ自治体を複数の順位に入れないでください。」の直後に入れる）
SENTENCE_D100 = (
    "自治体は、政令指定都市であれば市全体を1つの自治体として挙げ、区を別の順位にしないでください。"
    "東京都の特別区（23区）は、それぞれ別の自治体として挙げて構いません。"
    "温泉地名・地域名・半島名・山や川の名前などではなく、自治体の正式名称で挙げてください。"
    "自治体名には、その自治体が属する都道府県名を、自治体名のあとに全角のかっこで付けてください。"
)

# D-104: PUR_07 の表記を変更。第1回の表記は別の列に残す。
PURPOSE_RENAME = {"PUR_07": "海・川・湖のウォーターアクティビティ"}

# D-110: 注記を付けるのは九州と東北のみ（D-111: 他のブロックは付けない）
BLOCK_NOTE = {"B01": "北海道を除く", "B09": "沖縄県を除く"}


def area_phrase(area, members):
    """「［都道府県］内の」に当たる部分。"""
    if area["area_layer"] == "national":
        return "全国の"
    if area["area_layer"] == "prefecture":
        return area["area_name"] + "内の"
    names = "・".join(members)
    note = BLOCK_NOTE.get(area["area_id"])
    inner = names + ("。" + note if note else "")
    return "%s（%s）内の" % (area["area_name"], inner)


def scope_sentence(area, members):
    """D-146: 対象地域に含まれない自治体を挙げさせない文。全国には範囲の文を付けない。"""
    if area["area_layer"] == "prefecture":
        return (
            "%sに含まれない自治体は、1つも挙げないでください。"
            "書く前に、各自治体の所属都道府県が%sであるか確認してください。" % (area["area_name"], area["area_name"])
        )
    if area["area_layer"] == "region_block":
        return (
            "対象地域（%s）に含まれない自治体は、1つも挙げないでください。"
            "書く前に、各自治体の所属都道府県が対象地域に含まれるか確認してください。" % "・".join(members)
        )
    return ""


SENTENCE_NO_NOTES = "注記・訂正・補足の文は書かず、順位の行だけを出力してください。"


def build_text(season, traveler, itinerary, genre, area_ph, scope=""):
    return (
        "{season}に、{traveler}で{itin}旅行をする場合、{genre}を楽しめる{area}おすすめの旅行先（自治体）を、"
        "1位から最大10位まで教えてください。"
        "各順位に自治体を1つ挙げ、同じ自治体を複数の順位に入れないでください。"
        "{d100}"
        "{scope}"
        "その自治体を推薦する主な根拠となった、自治体内の具体的な観光スポットを1〜10件挙げてください。"
        "同じ自治体のスポットは、その自治体の順位にまとめてください。"
        "各順位には、{season}の{traveler}の{itin}旅行で{genre}を楽しむという条件に照らし、"
        "その自治体をその順位に選んだ理由を短く添えてください。"
        "自治体と観光スポットは、実在と所在地を確認できるものだけを挙げてください。"
        "10自治体に満たない場合は、確認できた自治体だけを回答してください。"
        "各順位は、自治体名・スポット名・理由を合わせて200字以内としてください。"
        "回答形式は「1位｜自治体名（その自治体が属する都道府県名）｜観光スポット名（複数の場合は「、」で区切る）｜この順位に選んだ理由」としてください。"
        "{nonotes}"
    ).format(season=season, traveler=traveler, itin=itinerary, genre=genre, area=area_ph, d100=SENTENCE_D100,
             scope=scope, nonotes=SENTENCE_NO_NOTES)


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True, help="第1回の質問一覧 ai_execution_list_v3.csv（読み取りのみ）")
    ap.add_argument("--out-full", required=True)
    ap.add_argument("--out-trial", required=True)
    ap.add_argument("--seed", type=int, default=20261201)
    args = ap.parse_args()

    src_sha = sha256_of(args.source)
    with open(args.source, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))

    # 都道府県と地方ブロックの対応は、第1回の一覧の区分から作る
    pref_of_block = OrderedDict()
    for r in rows:
        if r["area_layer"] == "prefecture" and r["region_block_id"]:
            pref_of_block.setdefault(r["region_block_id"], [])
            if r["area_name"] not in pref_of_block[r["region_block_id"]]:
                pref_of_block[r["region_block_id"]].append(r["area_name"])
    all_prefs = []
    for r in rows:
        if r["area_layer"] == "prefecture" and r["area_name"] not in all_prefs:
            all_prefs.append(r["area_name"])

    out_cols = [
        "question_id", "source_question_id", "run_id_source", "run_status",
        "area_id", "area_layer", "area_name", "region_block_id", "is_region_block_target",
        "expected_prefectures",
        "traveler_id", "traveler_wording", "traveler_weight_key",
        "purpose_id", "purpose_name_r2", "purpose_name_r1",
        "season_id", "season_name", "itinerary_id", "itinerary_name",
        "question_text", "prompt_version", "source_list_sha256",
    ]
    out = []
    for r in rows:
        layer = r["area_layer"]
        if layer == "prefecture":
            exp = [r["area_name"]]
            members = None
        elif layer == "region_block":
            members = pref_of_block[r["area_id"]]
            exp = members
        else:
            members = None
            exp = all_prefs
        genre = PURPOSE_RENAME.get(r["purpose_id"], r["purpose_name"])
        area_ph = area_phrase(r, members)
        text = build_text(r["season_name"], r["traveler_name"], r["itinerary_name"], genre, area_ph, scope_sentence(r, members))
        out.append({
            "question_id": "R2" + r["question_id"],
            "source_question_id": r["question_id"],
            "run_id_source": r["run_id"],
            "run_status": "not_started",
            "area_id": r["area_id"],
            "area_layer": layer,
            "area_name": r["area_name"],
            "region_block_id": r["region_block_id"],
            "is_region_block_target": r["is_region_block_target"],
            "expected_prefectures": "|".join(exp),
            "traveler_id": r["traveler_id"],
            "traveler_wording": r["traveler_name"],
            "traveler_weight_key": r["traveler_weight_key"],
            "purpose_id": r["purpose_id"],
            "purpose_name_r2": genre,
            "purpose_name_r1": r["purpose_name"],
            "season_id": r["season_id"],
            "season_name": r["season_name"],
            "itinerary_id": r["itinerary_id"],
            "itinerary_name": r["itinerary_name"],
            "question_text": text,
            "prompt_version": PROMPT_VERSION,
            "source_list_sha256": src_sha,
        })

    def write(path, data):
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=out_cols)
            w.writeheader()
            w.writerows(data)

    write(args.out_full, out)

    # 試行用: 都道府県 47 × ジャンル 8 に各 1 問、全国 × ジャンル 8 に各 1 問、
    # 地方ブロック 9 × ジャンル 8 に各 4 問（範囲外の検出を見るため多めにする）。
    # 季節・同行者・日帰り／宿泊は、シード固定の乱数で割り当てる（ブロックの 4 問は同行者・季節が重ならないようにする）。
    rng = random.Random(args.seed)
    index = {}
    for o in out:
        key = (o["area_id"], o["purpose_id"], o["traveler_id"], o["season_id"], o["itinerary_id"])
        index[key] = o
    area_ids = list(OrderedDict((o["area_id"], o["area_layer"]) for o in out).items())
    purposes = sorted({o["purpose_id"] for o in out})
    travelers = sorted({o["traveler_id"] for o in out})
    seasons = sorted({o["season_id"] for o in out})
    itins = sorted({o["itinerary_id"] for o in out})
    trial = []
    for area_id, layer in area_ids:
        n = 4 if layer == "region_block" else 1
        for p in purposes:
            tr = travelers[:]
            se = seasons[:]
            rng.shuffle(tr)
            rng.shuffle(se)
            for i in range(n):
                key = (area_id, p, tr[i % 4], se[i % 4], rng.choice(itins))
                trial.append(index[key])
    write(args.out_trial, trial)

    print("source_sha256", src_sha)
    print("full", len(out), "trial", len(trial))


if __name__ == "__main__":
    sys.exit(main())
