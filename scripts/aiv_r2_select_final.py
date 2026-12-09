#!/usr/bin/env python3
"""第 2 回出現率（ChatGPT）の最終データの選択（聞き直しの回答の採用）。API は呼ばない。入力は読み取りのみ。

聞き直しの 1 回分の結果を、直前の最終データ（選択表・照合表）に取り込んだ新しい版を作る。
採用規則（判断ログ D-188・D-220）: 対象の質問のうち、
  - 従来基準（aiv_r2_judge_quality.quality_reasons）に当たらず、
  - 内容の基準（content_flags）に、10 件未満以外の指摘がなく、
  - 件数が現在より少なくない（--require-increase のときは、現在より多い）
  ものだけを新しい回答に切り替える。それ以外は元の回答のまま。元の回答原文は変更しない。
  （例外 D-219 の 3 問は、この規則では扱わない。手作業で決めたもの）

使い方:
  python scripts/aiv_r2_select_final.py --prev-selection A.csv --prev-matches B.csv --rows r2_rows_X.csv \
    --responses r2_responses_X.csv --match r2_match_X.csv --targets targets.txt --tag X --out-dir <出力先> \
    [--out-name after_X] [--require-increase]
出力: r2_final_selection_<out-name>.csv、r2_final_matches_<out-name>.csv、r2_remaining_<tag>.txt（未改善の質問 ID）。
  既存のファイルは上書きしない。
"""
import argparse
import collections
import csv
import importlib.util
import os
import sys

_spec = importlib.util.spec_from_file_location(
    'aiv_r2_judge_quality', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'aiv_r2_judge_quality.py'))
jq = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(jq)


def decide(targets, new_rows_by_q, bad, current_counts, require_increase=False):
    """戻り値: (採用する質問の集合, 件数が減る・増えないため不採用の数, 未改善の質問 ID の列)。"""
    adopt = set()
    worse = 0
    for q in targets:
        rows = new_rows_by_q.get(q, [])
        flags = jq.content_flags(rows) if rows else {'行なし'}
        if q in bad or (flags - {'10件未満'}):
            continue
        cur = current_counts.get(q, 0)
        if (len(rows) <= cur) if require_increase else (len(rows) < cur):
            worse += 1
        else:
            adopt.add(q)
    remaining = [q for q in targets if q not in adopt]
    return adopt, worse, remaining


def write_csv(path, cols, rows):
    if os.path.exists(path):
        sys.exit(f'既に存在するため書きません: {path}')
    with open(path, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction='ignore')
        w.writeheader()
        w.writerows(rows)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--prev-selection', required=True)
    ap.add_argument('--prev-matches', required=True)
    ap.add_argument('--rows', required=True)
    ap.add_argument('--responses', required=True)
    ap.add_argument('--match', required=True)
    ap.add_argument('--targets', required=True, help='聞き直した質問 ID（1 行 1 件）')
    ap.add_argument('--tag', required=True, help='この聞き直しの名前（例 retry84）。source_attempt に入る')
    ap.add_argument('--out-dir', required=True)
    ap.add_argument('--out-name', help='出力ファイル名の after_ 以降（既定: after_<tag>）')
    ap.add_argument('--require-increase', action='store_true', help='件数が現在より多いときだけ採用（D-220 以降）')
    a = ap.parse_args(argv)
    rd = jq.read_csv
    reasons = jq.quality_reasons(rd(a.rows), rd(a.responses), rd(a.match))
    with open(a.targets, encoding='utf-8') as f:
        targets = f.read().split()
    by = collections.defaultdict(list)
    for r in rd(a.rows):
        by[r['question_id']].append(r)
    old = rd(a.prev_matches)
    cur = collections.Counter(r['question_id'] for r in old)
    adopt, worse, remaining = decide(targets, by, set(reasons), cur, a.require_increase)
    name = a.out_name or f'after_{a.tag}'
    os.makedirs(a.out_dir, exist_ok=True)
    sel = rd(a.prev_selection)
    for s in sel:
        if s['question_id'] in adopt:
            s['source_attempt'] = a.tag
            s['status'] = 'pass'
    write_csv(os.path.join(a.out_dir, f'r2_final_selection_{name}.csv'), ['question_id', 'source_attempt', 'status'], sel)
    cols = list(old[0].keys())
    new = [dict(r, source_attempt=a.tag) for r in rd(a.match) if r['question_id'] in adopt]
    allr = [r for r in old if r['question_id'] not in adopt] + new
    allr.sort(key=lambda r: (r['question_id'], int(r['rank'])))
    write_csv(os.path.join(a.out_dir, f'r2_final_matches_{name}.csv'), cols, allr)
    rem = os.path.join(a.out_dir, f'r2_remaining_{a.tag}.txt')
    if os.path.exists(rem):
        sys.exit(f'既に存在するため書きません: {rem}')
    with open(rem, 'w', encoding='utf-8') as f:
        f.write('\n'.join(remaining) + '\n')
    bq = collections.defaultdict(list)
    for r in allr:
        bq[r['question_id']].append(int(r['rank']))
    c = collections.Counter(len(v) for v in bq.values())
    gaps = sum(1 for v in bq.values() if sorted(v) != list(range(1, len(v) + 1)))
    print('対象', len(targets), '不合格', sum(1 for q in targets if q in reasons), '件数が足りず不採用', worse,
          '採用', len(adopt), '未改善', len(remaining))
    print('最終データ', len(allr), '行', len(bq), '問', '10件未満', sum(v for k, v in c.items() if k < 10), '順位の欠け', gaps)


if __name__ == '__main__':
    main()
