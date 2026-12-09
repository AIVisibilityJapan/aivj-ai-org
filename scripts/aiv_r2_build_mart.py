#!/usr/bin/env python3
"""第 2 回出現率（ChatGPT）の Mart（SQLite。版 r2_1.0）の作成。API は呼ばない。入力は読み取りのみ。

第 1 回 Mart v2.4 の自治体マスター・識別子・範囲・ジャンルを複製し、v2.4 と同じ表の構成
（appearance_measurement・municipality・municipality_identifier・scope・category・question・
question_municipality・rate・dimension_rate・source_provenance・build_metadata・build_validation）に、
第 2 回の順位 1〜10 の全回答表 r2_answer_row（スポット・理由の全文）を加える（判断ログ D-281）。
第 1 回 Mart の原本は変更しない。出現率の基準は 1〜7 位（D-280。率の CSV は aiv_r2_appearance_rate.py の出力）。
観察資源（asset）関連の表、field_dictionary、aiv_score、dimension_summary は作らない。
北海道・沖縄県の地方ブロック（該当なし）の行は作らない。出力先が既にあるときは作らない。
検証（appearance_build_validation）に失敗があっても作成は止めず、PASS/FAIL を記録する。

使い方:
  python scripts/aiv_r2_build_mart.py --master <Mart v2.4 の SQLite> --questions <第 2 回の質問一覧 CSV> \
    --selection <最終データの選択表 CSV> --matches <最終データの照合 CSV> \
    --rates <r2_appearance_rate_top7.csv> --dim-rates <r2_appearance_dimension_rate_top7.csv> \
    --rows-root <各回の r2_rows_*.csv を含むフォルダ（再帰で探す）> --original-rows <元の回答の r2_rows CSV> \
    --v5-dir <v5 の質問一覧 CSV のフォルダ> --out <出力する SQLite>
"""
import argparse
import sqlite3,csv,collections,json,hashlib,os,glob,datetime,sys


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ('master', 'questions', 'selection', 'matches', 'rates', 'dim-rates', 'rows-root',
                 'original-rows', 'v5-dir', 'out'):
        ap.add_argument('--' + name, required=True)
    a = ap.parse_args(argv)
    rd=lambda p:list(csv.DictReader(open(p,encoding='utf-8-sig')))
    src=sqlite3.connect(f'file:{a.master}?mode=ro',uri=True)
    sha=lambda p:hashlib.sha256(open(p,'rb').read()).hexdigest()
    P=a.out
    if os.path.exists(P): sys.exit(f'既に存在するため作りません: {P}')
    d=sqlite3.connect(P);d.execute('pragma journal_mode=off');d.execute('pragma synchronous=off')
    def sql(n): return src.execute("select sql from sqlite_master where name=?",(n,)).fetchone()[0]
    for n in ['appearance_measurement','appearance_municipality','appearance_municipality_identifier','appearance_scope','appearance_category','appearance_source_provenance','appearance_build_metadata','appearance_build_validation','appearance_rate']: d.execute(sql(n))
    d.execute("""CREATE TABLE appearance_question (question_id TEXT PRIMARY KEY, question_text TEXT NOT NULL, category_id TEXT NOT NULL REFERENCES appearance_category(category_id), scope TEXT NOT NULL, scope_target_id TEXT NOT NULL, traveler_type TEXT NOT NULL, season TEXT NOT NULL, itinerary TEXT NOT NULL, question_version TEXT NOT NULL, provenance_id TEXT NOT NULL REFERENCES appearance_source_provenance(provenance_id))""")
    d.execute("""CREATE TABLE appearance_question_municipality (question_id TEXT NOT NULL REFERENCES appearance_question(question_id), municipality_id TEXT NOT NULL REFERENCES appearance_municipality(municipality_id), min_candidate_rank INTEGER NOT NULL CHECK(min_candidate_rank BETWEEN 1 AND 10), category_id TEXT NOT NULL, scope TEXT NOT NULL, scope_target_id TEXT NOT NULL, traveler_type TEXT NOT NULL, season TEXT NOT NULL, itinerary TEXT NOT NULL, measurement_origin TEXT NOT NULL, resolution_status TEXT NOT NULL, provenance_id TEXT NOT NULL REFERENCES appearance_source_provenance(provenance_id), PRIMARY KEY(question_id, municipality_id))""")
    d.execute("""CREATE TABLE appearance_dimension_rate (measurement_version TEXT NOT NULL, municipality_id TEXT NOT NULL REFERENCES appearance_municipality(municipality_id), dimension_type TEXT NOT NULL CHECK(dimension_type IN ('traveler','season','itinerary')), dimension_value TEXT NOT NULL, appearance_count INTEGER NOT NULL, valid_response_count INTEGER NOT NULL, appearance_rate REAL NOT NULL, formal_or_derived TEXT NOT NULL CHECK(formal_or_derived='DERIVED'), value_status TEXT NOT NULL, provenance_id TEXT NOT NULL REFERENCES appearance_source_provenance(provenance_id), PRIMARY KEY(measurement_version,municipality_id,dimension_type,dimension_value))""")
    d.execute("""CREATE TABLE r2_answer_row (question_id TEXT NOT NULL REFERENCES appearance_question(question_id), candidate_rank INTEGER NOT NULL CHECK(candidate_rank BETWEEN 1 AND 10), municipality_id TEXT NOT NULL REFERENCES appearance_municipality(municipality_id), municipality_raw TEXT NOT NULL, spots_raw TEXT, reason_raw TEXT, source_attempt TEXT NOT NULL, in_formal_rank_cutoff INTEGER NOT NULL CHECK(in_formal_rank_cutoff IN (0,1)), provenance_id TEXT NOT NULL REFERENCES appearance_source_provenance(provenance_id), PRIMARY KEY(question_id,candidate_rank))""")
    for n in ['appearance_municipality','appearance_municipality_identifier','appearance_scope']:
        rows=src.execute(f'select * from {n}').fetchall();d.executemany(f'insert into {n} values({",".join("?"*len(rows[0]))})',rows)
    Q={q['question_id']:q for q in rd(a.questions)}
    SEL=a.selection;MAT=a.matches
    sel={s['question_id']:s['source_attempt'] for s in rd(SEL)}
    v5text={}
    for n in ('61','34','20','14','10','9','6'):
        for r in rd(glob.glob(f'{a.v5_dir}/**/ai_execution_list_r2_v5test_{n}_v5.csv',recursive=True)[0]): v5text[(f'v5test{n}',r['question_id'])]=r['question_text']
    PV='PROV_R2_FINAL_AFTER_RETRY91';PM='PROV_R2_MUNICIPALITY_MASTER_V24'
    d.executemany('insert into appearance_source_provenance values(?,?,?,?,?,?,?,?,?,?)',[
    (PV,'FORMAL','データ/private/05-測定データ/01-出現率/2026年第2回/04_解析結果/本番/gpt-6-luna_none_v3/最終データ_v3/r2_final_matches_after_retry91.csv',sha(MAT),json.dumps({'selection_sha256':sha(SEL)}),'第2回出現率（ChatGPT gpt-6-luna、effort none）の最終データ。14,592問・145,911行','FORMAL','順位1〜10を保持。出現率は1〜7位（社長決定 D-280）。質問×自治体は1回だけ数える。重み付けなし','municipality_master_v2.4','none'),
    (PM,'SUPPORTING','Report Mart v2.4 正式データ（appearance_municipality・identifier・scope・category）','59bf48b74bd9a9af2587efa809a2b671c6d15a49a0118cce3b8387304aac50ff','{}','自治体マスター（照合に使用。原本は変更していない）','DERIVED','第1回Mart v2.4 の自治体マスターをそのまま使用','municipality_master_v2.4','none')])
    d.executemany('insert into appearance_category values(?,?,?,?,?)',[c[:4]+('ai_execution_list_r2_v3.csv（第2回の質問一覧）',) for c in src.execute('select category_id,category_name,category_slug,valid_response_count_all_scopes,category_contract_source from appearance_category')])
    MV='r2_v1';FR='r2_v1.0.0_rank1-7';MID='APPEARANCE_R2_V1'
    now=datetime.datetime.now(datetime.timezone.utc).isoformat()
    d.execute('insert into appearance_measurement values(?,?,?,?,?,?,?,?,?,?,?,?)',(MID,'Appearance Rate R2 (municipality ranking)',MV,FR,'r2_v3','municipality_master_v2.4','none','v3.0',7,10,'順位1〜10を保持（r2_answer_row・appearance_question_municipality）。出現率の基準は1〜7位。参考の1〜3位・1〜10位の集計は別CSV',now))
    qrows=[]
    for q,qa in Q.items():
        at=sel[q];t=v5text.get((at,q),qa['question_text']);qv='r2_v3' if (at,q) not in v5text else 'r2_v3_spot10(v5)'
        qrows.append((q,t,qa['purpose_id'],qa['area_layer'],qa['area_id'],qa['traveler_wording'],qa['season_name'],qa['itinerary_name'],qv,PV))
    d.executemany('insert into appearance_question values(?,?,?,?,?,?,?,?,?,?)',qrows)
    def f(att):
        if att=='original': return a.original_rows
        for x in glob.glob(f'{a.rows_root}/**/r2_rows_{att}.csv',recursive=True):
            if os.path.exists(x): return x
    txt={}
    for att in set(sel.values()):
        for r in rd(f(att)):
            if sel.get(r['question_id'])==att: txt[(r['question_id'],int(r['rank']))]=(r['spots_raw'],r['reason_raw'])
    ans=[];minrank=collections.defaultdict(lambda:99)
    for r in rd(MAT):
        q=r['question_id'];k=int(r['rank']);t=txt[(q,k)]
        ans.append((q,k,r['municipality_id'],r['municipality_raw'],t[0],t[1],r['source_attempt'],1 if k<=7 else 0,PV))
        minrank[(q,r['municipality_id'])]=min(minrank[(q,r['municipality_id'])],k)
    assert len(ans)==145911 and len(minrank)==145911
    d.executemany('insert into r2_answer_row values(?,?,?,?,?,?,?,?,?)',ans)
    d.executemany('insert into appearance_question_municipality values(?,?,?,?,?,?,?,?,?,?,?,?)',[(q,m,mr,Q[q]['purpose_id'],Q[q]['area_layer'],Q[q]['area_id'],Q[q]['traveler_wording'],Q[q]['season_name'],Q[q]['itinerary_name'],sel[q],'MATCHED',PV) for (q,m),mr in minrank.items()])
    R7=rd(a.rates)
    mu={r[0]:r for r in src.execute('select municipality_id,prefecture_code,region_block_id from appearance_municipality')}
    rate=[];msha=sha(MAT)
    for i,r in enumerate(R7,1):
        sc=r['scope'];cat=r['category_id'] or None
        mt='overall_all_scopes_rate' if sc=='all_scopes' and not cat else 'category_all_scopes_rate' if sc=='all_scopes' else 'category_scope_rate' if cat else 'overall_scope_rate'
        n=int(r['appearance_count'])
        rate.append((i,MID,MV,FR,r['municipality_id'],r['municipality_name'],r['official_municipality_code'],mu[r['municipality_id']][1],r['prefecture_name'],mu[r['municipality_id']][2],r['region_block_name'] or None,sc,r['scope_target_id'],r['scope_target_name'],cat,r['category_name'] if cat else None,mt,n,int(r['valid_response_count']),float(r['appearance_rate']),7,'FORMAL' if sc=='all_scopes' and not cat else 'DERIVED','VALUE' if n>0 else 'EXPLICIT_ZERO','r2_v3','municipality_master_v2.4','v3.0','PROV_R2_FINAL_AFTER_RETRY91','see provenance',f'row={i}',PV,'rank1-7; dedup; no weighting (D-280)'))
    d.executemany('insert into appearance_rate values('+','.join('?'*31)+')',rate)
    d.executemany('insert into appearance_dimension_rate values(?,?,?,?,?,?,?,?,?,?)',[(MV,r['municipality_id'],r['dimension_type'],r['dimension_value'],int(r['appearance_count']),int(r['valid_response_count']),float(r['appearance_rate']),'DERIVED','VALUE' if int(r['appearance_count'])>0 else 'EXPLICIT_ZERO',PV) for r in rd(a.dim_rates)])
    d.execute('insert into appearance_build_metadata values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',('r2_1.0',MV,FR,'municipality_master_v2.4','none',1747,1741,1741,6,23,0,0,'NOT_APPLICABLE',0,'NOT_APPLICABLE','NOT_APPLICABLE_R2_MUNICIPALITY_RANKING',1,now,14592,14592,0))
    d.commit()
    one=lambda q:d.execute(q).fetchone()[0]
    chk=[('question_count',one('select count(*) from appearance_question'),14592),('answer_rows',one('select count(*) from r2_answer_row'),145911),('question_municipality_pairs',one('select count(*) from appearance_question_municipality'),145911),
    ('rank1_7_pairs_equals_all_scopes_sum',one("select sum(appearance_count) from appearance_rate where scope='all_scopes' and category_id is null"),one('select count(*) from appearance_question_municipality where min_candidate_rank<=7')),
    ('rate_rows',one('select count(*) from appearance_rate'),len(R7)),('dimension_rows',one('select count(*) from appearance_dimension_rate'),17410),
    ('questions_without_answer',one('select count(*) from appearance_question q where not exists(select 1 from r2_answer_row a where a.question_id=q.question_id)'),0),
    ('rate_gt_1',one('select count(*) from appearance_rate where appearance_rate>1'),0),('fk_violations',len(d.execute('pragma foreign_key_check').fetchall()),0),
    ('questions_below_10_ranks',one('select count(*) from (select question_id from r2_answer_row group by 1 having count(*)<10)'),6)]
    for k,o,e in chk:
        st='PASS' if str(o)==str(e) else 'FAIL';d.execute('insert into appearance_build_validation values(?,?,?,?,?)',(k,st,str(o),str(e),'R2 Mart build check'));print(k,o,e,st)
    ic=d.execute('pragma integrity_check').fetchone()[0];d.execute('insert into appearance_build_validation values(?,?,?,?,?)',('integrity_check','PASS' if ic=='ok' else 'FAIL',ic,'ok','R2 Mart build'))
    d.commit();d.close();print(os.path.getsize(P),ic)



if __name__ == "__main__":
    main()
