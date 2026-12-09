#!/usr/bin/env python3
"""第 2 回出現率（ChatGPT）の出現率の計算。API は呼ばない。入力は読み取りのみ。

定義（第 1 回 Mart v2.4 の appearance_rate・appearance_dimension_rate と同じ形）:
- 出現数 = 質問のうち、その自治体の最小順位が K 以下の質問の数（質問×自治体で 1 回。重みなし）。
- 分母 = その範囲（全体・全国・地方ブロック・都道府県）とジャンルの質問数。
- 同行者・季節・旅程別は、その値の質問数を分母にする。
- 対象は自治体マスターの measurement_target_flag=1 の自治体（出現 0 も明示）。
- 地方ブロックの区分がない自治体（北海道・沖縄県）には地方ブロックの行を作らない。
判断ログ D-279・D-280（K=7 を採用、K=3・K=10 は参考）。第 1 回（K=3）とは比較できない。

使い方:
  python scripts/aiv_r2_appearance_rate.py --matches <最終データの照合 CSV> \
    --questions <第 2 回の質問一覧 CSV> --master <Mart v2.4 の SQLite> --k 7 --out-dir <出力先>
出力: r2_appearance_rate_top{K}.csv、r2_appearance_dimension_rate_top{K}.csv、
      r2_appearance_rate_summary_top{K}.json（既存のファイルは上書きしない）。
"""
import argparse
import collections
import csv
import json
import os
import sqlite3
import sys

RATE_COLS = ['municipality_id', 'official_municipality_code', 'municipality_name', 'prefecture_name',
             'region_block_name', 'scope', 'scope_target_id', 'scope_target_name', 'category_id',
             'category_name', 'appearance_count', 'valid_response_count', 'appearance_rate', 'rank_cutoff']
DIM_COLS = ['municipality_id', 'municipality_name', 'dimension_type', 'dimension_value',
            'appearance_count', 'valid_response_count', 'appearance_rate', 'rank_cutoff']
DIMS = (('traveler', 'traveler_wording'), ('season', 'season_name'), ('itinerary', 'itinerary_name'))


def read_csv(path):
    with open(path, encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def min_ranks(match_rows):
    """(question_id, municipality_id) -> 最小順位。照合が matched のものだけ。"""
    best = {}
    for r in match_rows:
        if r.get('match_status') != 'matched' or not r.get('municipality_id'):
            continue
        key = (r['question_id'], r['municipality_id'])
        rank = int(r['rank'])
        if key not in best or rank < best[key]:
            best[key] = rank
    return best


def question_scope(q):
    """質問の範囲（scope, scope_id）。"""
    return q['area_layer'], q['area_id']


def compute(match_rows, questions, municipalities, categories, k):
    """戻り値: (率の行, 同行者・季節・旅程別の行)。municipalities は measurement_target_flag=1 の行の列。"""
    qmap = {q['question_id']: q for q in questions}
    pairs = min_ranks(match_rows)
    # 分母
    den = collections.Counter()
    dim_den = collections.Counter()
    for q in questions:
        sc = question_scope(q)
        for cat in ('', q['purpose_id']):
            den[('all_scopes', '__ALL_SCOPES__', cat)] += 1
            den[(sc[0], sc[1], cat)] += 1
        for dtype, col in DIMS:
            dim_den[(dtype, q[col])] += 1
    # 出現数
    cnt = collections.Counter()
    dcnt = collections.Counter()
    for (qid, mid), rank in pairs.items():
        if rank > k:
            continue
        q = qmap[qid]
        sc = question_scope(q)
        for cat in ('', q['purpose_id']):
            cnt[(mid, 'all_scopes', '__ALL_SCOPES__', cat)] += 1
            cnt[(mid, sc[0], sc[1], cat)] += 1
        for dtype, col in DIMS:
            dcnt[(mid, dtype, q[col])] += 1
    scope_names = {('all_scopes', '__ALL_SCOPES__'): '全体', ('national', 'A00'): '全国'}
    for q in questions:
        scope_names.setdefault(question_scope(q), q['area_name'])
    scope_names = {(s, i): n for (s, i), n in ((key, name) for key, name in scope_names.items())}
    cat_order = [''] + sorted(categories)
    cat_name = {'': '全ジャンル', **categories}
    rate_rows = []
    dim_rows = []
    for m in municipalities:
        mid = m['municipality_id']
        scopes = [('all_scopes', '__ALL_SCOPES__', '全体'), ('national', 'A00', '全国'),
                  ('prefecture', 'P' + m['prefecture_code'], m['prefecture_name'])]
        if m.get('region_block_id'):
            scopes.append(('region_block', m['region_block_id'], m['region_block_name']))
        for scope, sid, sname in scopes:
            for cat in cat_order:
                d = den[(scope, sid, cat)]
                n = cnt[(mid, scope, sid, cat)]
                rate_rows.append({
                    'municipality_id': mid, 'official_municipality_code': m['official_municipality_code'],
                    'municipality_name': m['municipality_name'], 'prefecture_name': m['prefecture_name'],
                    'region_block_name': m.get('region_block_name') or '', 'scope': scope,
                    'scope_target_id': sid, 'scope_target_name': sname, 'category_id': cat,
                    'category_name': cat_name[cat], 'appearance_count': n, 'valid_response_count': d,
                    'appearance_rate': f'{(n / d if d else 0.0):.10f}', 'rank_cutoff': k})
        for dtype, col in sorted(DIMS):
            values = sorted({v for (t, v) in dim_den if t == dtype})
            for v in values:
                d = dim_den[(dtype, v)]
                n = dcnt[(mid, dtype, v)]
                dim_rows.append({
                    'municipality_id': mid, 'municipality_name': m['municipality_name'],
                    'dimension_type': dtype, 'dimension_value': v, 'appearance_count': n,
                    'valid_response_count': d, 'appearance_rate': f'{(n / d if d else 0.0):.10f}',
                    'rank_cutoff': k})
    return rate_rows, dim_rows, pairs


def write_csv(path, cols, rows):
    if os.path.exists(path):
        sys.exit(f'既に存在するため書きません: {path}')
    with open(path, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)


def load_master(master_path):
    con = sqlite3.connect(f'file:{master_path}?mode=ro', uri=True)
    con.row_factory = sqlite3.Row
    munis = [dict(r) for r in con.execute(
        'select * from appearance_municipality where measurement_target_flag=1 order by rowid')]
    cats = {r['category_id']: r['category_name'] for r in con.execute(
        'select category_id, category_name from appearance_category')}
    con.close()
    return munis, cats


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--matches', required=True, help='最終データの照合 CSV（r2_final_matches_after_*.csv）')
    ap.add_argument('--questions', required=True, help='第 2 回の質問一覧 CSV')
    ap.add_argument('--master', required=True, help='自治体マスターを含む Mart v2.4 の SQLite（読み取りのみ）')
    ap.add_argument('--k', type=int, required=True, help='出現率を数える順位（採用値は 7）')
    ap.add_argument('--out-dir', required=True)
    args = ap.parse_args(argv)
    os.makedirs(args.out_dir, exist_ok=True)
    munis, cats = load_master(args.master)
    questions = read_csv(args.questions)
    matches = read_csv(args.matches)
    rate_rows, dim_rows, pairs = compute(matches, questions, munis, cats, args.k)
    tag = f'top{args.k}'
    write_csv(os.path.join(args.out_dir, f'r2_appearance_rate_{tag}.csv'), RATE_COLS, rate_rows)
    write_csv(os.path.join(args.out_dir, f'r2_appearance_dimension_rate_{tag}.csv'), DIM_COLS, dim_rows)
    total = sum(1 for r in pairs.values() if r <= args.k)
    overall = [r for r in rate_rows if r['scope'] == 'all_scopes' and not r['category_id']]
    top = sorted(overall, key=lambda r: -int(r['appearance_count']))[:5]
    summary = {
        'rank_cutoff': args.k, 'questions': len(questions), 'question_municipality_pairs': len(pairs),
        'pairs_within_cutoff': total,
        'municipalities_with_appearance': sum(1 for r in overall if int(r['appearance_count']) > 0),
        'target_municipalities': len(munis), 'rate_rows': len(rate_rows), 'dimension_rows': len(dim_rows),
        'top5_overall': [{'municipality': r['municipality_name'], 'count': int(r['appearance_count']),
                          'rate': float(r['appearance_rate'])} for r in top]}
    spath = os.path.join(args.out_dir, f'r2_appearance_rate_summary_{tag}.json')
    if os.path.exists(spath):
        sys.exit(f'既に存在するため書きません: {spath}')
    with open(spath, 'w', encoding='utf-8') as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    main()
