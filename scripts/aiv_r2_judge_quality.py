#!/usr/bin/env python3
"""第 2 回出現率（ChatGPT）の回答の品質判定。API は呼ばない。入力は読み取りのみ。

質問ごとに、次のいずれかに当たれば不合格（bad）とする（判断ログ D-164・D-184〜D-196）。
従来基準（解析・自治体照合の結果から）: 行の形式不備、理由の空欄、順位の重複、同じ自治体の重複、
  順位の欠け、行なし、状態が completed でない、範囲外、照合不能（unmatched・都道府県名・集計参照）。
内容の基準（回答の本文から。content_flags）: 10 件未満、注記・訂正・断り書き、他自治体のスポットの明記、
  施設型スポットの重複（広域スポットの重複は可。WIDE の語を含むもの、WIDE_OK に挙げたもの）。

使い方:
  python scripts/aiv_r2_judge_quality.py --rows r2_rows_X.csv --responses r2_responses_X.csv \
    --match r2_match_X.csv --out-dir <出力先> --tag X
出力: bad_X.txt（従来基準で不合格の質問 ID）。既存のファイルは上書きしない。
"""
import argparse
import collections
import csv
import os
import re
import sys

NOTE = re.compile('※|要確認|除外し|閉園|閉館|休止|廃止|対象外|含まれ|訂正|失礼|恐縮|申し訳|推薦できません|なお')
WIDE = re.compile('山|岳|峠|湖|沼|池|川|渓谷|峡|滝|高原|半島|島|海岸|海|浜|湾|岬|平野|盆地|温泉郷|街道|ライン|ルート|道|平原|原|連峰|アルプス|国立公園|国定公園|公園|大橋|橋|鉄道|線|富士|スカイ|ロード|海峡|諸島|湿原|砂丘|洞|峰')
# D-196: 社長確認のうえ広域として扱うスポット
WIDE_OK = {'四国カルスト', '渡良瀬遊水地', '五色台', '早明浦ダム', '瓶ヶ森', '奥入瀬渓流', '霞ヶ浦', '皿ヶ嶺', '鏡ヶ成'}
ROW_FLAGS = ('malformed_row', 'empty_reason', 'duplicate_rank', 'duplicate_municipality_text')
RESP_FLAGS = ('no_rows', 'rank_gap')


def read_csv(path):
    with open(path, encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def content_flags(rows):
    """1 つの質問の行（rank・municipality_raw・spots_raw・reason_raw を持つ dict の列）の内容の指摘。"""
    f = set()
    if len(rows) < 10:
        f.add('10件未満')
    if any(NOTE.search(r['reason_raw'] + r['spots_raw']) for r in rows):
        f.add('注記・訂正')
    for r in rows:
        sp = r['spots_raw']
        own = re.sub(r'（.*', '', r['municipality_raw'])
        m = re.findall(r'（([^）]*?[市区町村])[^）]*）', sp)
        bad = [x for x in m if x and own and x not in own and own not in x]
        if bad or re.search('所在地は|に所在|内ではない', sp + r['reason_raw']):
            f.add('他自治体のスポットと明記')
            break
    where = collections.defaultdict(set)
    for r in rows:
        for x in r['spots_raw'].split('、'):
            x = x.strip()
            if x:
                where[x].add(r['rank'])
    if any(len(s) > 1 and not WIDE.search(k) and k not in WIDE_OK for k, s in where.items()):
        f.add('施設型スポットの重複')
    return f


def quality_reasons(row_rows, resp_rows, match_rows):
    """従来基準の不合格理由。戻り値: {question_id: {理由, ...}}（不合格の質問だけ）。"""
    reasons = collections.defaultdict(set)
    for r in row_rows:
        for f in r['flags'].split(';'):
            if f in ROW_FLAGS:
                reasons[r['question_id']].add(f)
    for r in resp_rows:
        for f in r['flags'].split(';'):
            if f in RESP_FLAGS:
                reasons[r['question_id']].add(f)
        if r['status'] != 'completed':
            reasons[r['question_id']].add('incomplete')
    for x in match_rows:
        s = x['match_status']
        if s == 'out_of_scope_region':
            reasons[x['question_id']].add('範囲外')
        elif s in ('unmatched', 'prefecture_name', 'aggregate_reference'):
            reasons[x['question_id']].add('照合不能')
    return dict(reasons)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--rows', required=True)
    ap.add_argument('--responses', required=True)
    ap.add_argument('--match', required=True)
    ap.add_argument('--out-dir', required=True)
    ap.add_argument('--tag', required=True)
    a = ap.parse_args(argv)
    resp = read_csv(a.responses)
    reasons = quality_reasons(read_csv(a.rows), resp, read_csv(a.match))
    allq = {r['question_id'] for r in resp}
    bad = sorted(q for q in allq if q in reasons)
    os.makedirs(a.out_dir, exist_ok=True)
    out = os.path.join(a.out_dir, f'bad_{a.tag}.txt')
    if os.path.exists(out):
        sys.exit(f'既に存在するため書きません: {out}')
    with open(out, 'w', encoding='utf-8') as f:
        f.write('\n'.join(bad))
    print('questions', len(allq), 'bad', len(bad), 'ok', len(allq) - len(bad))
    print(collections.Counter(x for q in bad for x in reasons[q]))


if __name__ == '__main__':
    main()
