#!/usr/bin/env python3
"""資源 並べ替え・改名ツール（stage専用）。仕様: 福岡市 並べ替え・改名モード 仕様案（2026-11-19、社長確認済み）

既存の aiv_resource_append_v2.py は変更しない。このツールは、1自治体の Top3 枠の入れ替え、既存資産の改名
（資産IDは維持・旧名は別名へ）、新規資産・別名の追加を、stage にだけ書き出す。

- 入力（baseline）は読み取りのみ。実行前後の SHA256 を比較し、変わっていれば失敗。
- 出力は --stage-root（存在しない新規フォルダ）だけ。正式ポインタ・Gate・PPTX には触れない。
- 差分を expected_diff.csv に全件出す。人の承認なしに stage を次へ進めない（このツールは承認を判断しない）。
- 対象自治体以外の変更が1行でもあれば FAIL。
- 承認番号は指定CSVの列に人が書く。このツールは採番しない。

指定CSV（--spec-file）の列:
  op                  SLOT / RENAME / ALIAS / NEWASSET / ADDRNOTE / RELFIX / CLEAR
  municipality_id     対象自治体（全行で同一であること）
  asset_id            既存の資産ID。新規は NEW:<正規名>（決定的採番）
  name                RENAME: 新しい正規名 / NEWASSET: 正規名 / ALIAS: 追加する別名
  slot                SLOT: 1〜（最終状態を全枠指定する）。すでに枠にある資産は、source_tier と source_record_ids を指定し現行と違うときだけ出典の段階を変える（空なら変えない）
  source_tier         SLOT: APPEARANCE_RANK_1_3 / APA_RESOURCE / APPEARANCE_RANK_4_5
  source_record_ids   SLOT: 根拠の記録ID（新しい枠のとき必須）
  new_resource_type / new_resource_subtype   NEWASSET: 種別（必須）
  address_original, address_municipality, official_evidence_url, evidence_kind(APA_REASON/APPEARANCE_CANDIDATE)
                      NEWASSET: 必須（実在と所在の根拠）
                      ADDRNOTE: address_original だけ必須（既存資産の住所注記を、この文言に置き換える。master と relation の notes の address= の部分だけを直し、
                      旧い文言は ADDRESS_NOTE_UPDATED の記録として残す。名称・種別・関係・枠・別名は変えない）
                      RELFIX: 既存資産の関係を REGIONAL_CONTEXT または BROAD_AREA（D-090・2026-11-27 追加）から SELF_RESOURCE に訂正する（新しい SELF の行を追記し、旧い行は SUPERSEDED。追記ツールと同じ扱い）。
                      address_original・address_municipality（対象自治体と一致）・official_evidence_url・evidence_kind が必須。
  slot                CLEAR: 空にする枠の番号（名称・関係・出典を消し、promotion_reason=NO_ELIGIBLE_CANDIDATE の空の枠にする。asset_id は空でよい）。
                      SLOT と CLEAR を合わせて、現行の埋まっている枠を全て 1 回ずつ指定する（すでに空の枠は省略してよい）。埋まった枠は先頭から連続していること。
  audit_ref, president_confirmation_ref   全行で必須（人が記入。空なら不採用）
  ※ 住所・URL・承認番号などの自由記入欄に、区切り文字 '|' や制御文字を含めてはならない（notes の区切りが壊れるため）。
"""
from __future__ import annotations

import argparse
import csv
import datetime
import hashlib
import json
import re
import sys
from pathlib import Path

import pandas as pd

SLOT_COLS = ["municipality_id", "municipality_name", "display_slot", "common_asset_id", "canonical_name", "source_tier", "source_namespace",
             "source_record_id", "appearance_candidate_rank", "apa_source_information", "dedup_reason", "promotion_reason", "resource_scope",
             "relation_type", "relation_status", "relation_evidence_id", "verification_status", "asset_status"]
TIERS = ("APPEARANCE_RANK_1_3", "APA_RESOURCE", "APPEARANCE_RANK_4_5")
COMMON_REQ = ["op", "municipality_id", "asset_id", "audit_ref", "president_confirmation_ref"]
NEW_REQ = ["name", "new_resource_type", "new_resource_subtype", "address_original", "address_municipality", "official_evidence_url", "evidence_kind"]


class Stop(Exception):
    pass


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def rd(p: Path) -> pd.DataFrame:
    # "NA" "null" "None" などの文字列を欠損値に変えない（keep_default_na=False）。変えると変更検査が見逃す
    return pd.read_csv(p, encoding="utf-8-sig", dtype=str, keep_default_na=False, na_filter=False)


def bare(m: str) -> str:
    return m[5:] if m.startswith("MUNI_") else m


# 旧形式の自治体ID（共通資産台帳の関係表に残っているもの）と MUNI_ 形式の対応。関係表の照合にだけ使う（台帳は書き換えない）。
# HKD_M_003 = 小樽市(012033)。根拠: 台帳 v1.1.50 で HKD_M_003 を持つ 5 資産が全て小樽市の名称
# （小樽市観光エリア・小樽市歴史文化館・小樽市海浜公園・小樽市観光交流センター・小樽運河）、旧 APA 対応表でも小樽市歴史文化館が HKD_M_003（D-146、2026-12-03 社長承認）。
LEGACY_MUNICIPALITY_ID = {"HKD_M_003": "012033"}


def rbare(m: str) -> str:
    """関係表の自治体IDを MUNI_ 抜きの形にそろえる（旧形式IDは対応表で読み替える）。"""
    return LEGACY_MUNICIPALITY_ID.get(m, bare(m))


def pre(m: str) -> str:
    return m if m.startswith("MUNI_") else "MUNI_" + m


def norm(s: str) -> str:
    return s.replace(" ", "").replace("　", "")


def bad_note_text(v: str) -> bool:
    """notes の区切り ' | ' を壊す文字・制御文字を含むか（H2）。"""
    return "|" in v or any(ord(c) < 32 or ord(c) == 127 for c in v)


def new_asset_id(mid: str, name: str) -> str:
    # aiv_resource_append_v2.py と同じ決定的採番
    return "AIV_COMMON_ASSET_PREFLIGHT_" + hashlib.sha256(f"{pre(mid)}|{name.strip()}".encode("utf-8")).hexdigest()[:20].upper()


def pick(base: Path, pat: str) -> Path:
    c = sorted(base.glob(pat))
    if not c:
        raise Stop(f"baseline に {pat} が無い")
    vk = lambda p: [int(x) for x in re.findall(r"\d+", re.sub(r"^[^_]*", "", p.stem.split("_formal_slots")[0]))] or [0]
    c.sort(key=vk)
    if len(c) > 1 and vk(c[-1]) == vk(c[-2]):
        raise Stop(f"{pat} の最新版が一意に決まらない: {[x.name for x in c[-2:]]}")
    return c[-1]


def _assert_baseline_current(formal_root, allow_unverified, files):
    """層 D: baseline の台帳が正式ルートの現行ポインタと SHA で一致することを確かめる。古ければ停止する。"""
    if not formal_root:
        if allow_unverified:
            return
        raise Stop("--formal-root が必要（baseline が現行版か検査するため）。試験時のみ --allow-unverified-baseline")
    import importlib.util as _iu
    _p = Path(__file__).resolve().parent / "aiv_assert_current.py"
    _s = _iu.spec_from_file_location("aiv_assert_current", _p); _m = _iu.module_from_spec(_s); _s.loader.exec_module(_m)
    cur, _ver = _m.load_resolver()(Path(formal_root))
    stale = [str(p) for p, _k, st in _m.compare(cur, list(files)) if st == "STALE"]
    if stale:
        raise Stop("baseline が現行版と違う（古い台帳は土台にできない）: " + "; ".join(stale))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline-root", required=True)
    ap.add_argument("--spec-file", required=True)
    ap.add_argument("--measured-names", nargs="*", default=[], help="測定の固有名詞を含むCSV（列 candidate_name 等）。NEWASSET の名称照合に使う")
    ap.add_argument("--allow-no-measured", action="store_true", help="試験用（正式実行では使わない）")
    ap.add_argument("--formal-root", default=None, help="正式ルート。baseline が現行ポインタと一致することの検査に使う（層 D）")
    ap.add_argument("--allow-unverified-baseline", action="store_true", help="試験用: 現行版の検査を省略する（正式実行では使わない）")
    ap.add_argument("--stage-root", required=True)
    ap.add_argument("--version", required=True)
    ap.add_argument("--now", required=True)
    a = ap.parse_args()
    if not re.fullmatch(r"\d+\.\d+\.\d+", a.version):
        raise Stop(f"--version は 1.5.57 の形で指定する（フォルダを作る前に検査）: {a.version}")
    try:
        datetime.datetime.fromisoformat(a.now)
    except ValueError:
        raise Stop(f"--now は ISO 形式（例 2026-11-20T12:00:00+09:00）で指定する: {a.now}")

    base, stage = Path(a.baseline_root), Path(a.stage_root)
    if base.resolve() in stage.resolve().parents or stage.resolve() == base.resolve():
        raise Stop("stage-root が baseline の中にある")
    tmp_stage = stage.with_name(stage.name + ".tmp")
    failed_stage = stage.with_name(stage.name + ".FAILED")
    for q in (stage, tmp_stage, failed_stage):
        if q.exists():
            raise Stop(f"stage-root（または作業中・失敗の残り）が既に存在する: {q}")
    if not a.measured_names and not a.allow_no_measured:
        raise Stop("--measured-names が必須（試験時のみ --allow-no-measured）")

    f = {"master": pick(base, "common_tourism_asset_master_v*.csv"), "alias": pick(base, "common_tourism_asset_alias_v*.csv"),
         "rel": pick(base, "common_asset_municipality_relation_v*.csv"), "slots": pick(base, "diagnostic_selector_v*_formal_slots_*.csv")}
    _assert_baseline_current(a.formal_root, a.allow_unverified_baseline, list(f.values()))
    before = {k: sha(p) for k, p in f.items()}
    master, alias, rel, slots = (rd(f[k]) for k in ("master", "alias", "rel", "slots"))
    mnames = dict(zip(slots.municipality_id, slots.municipality_name))

    spec = rd(Path(a.spec_file))
    for c in COMMON_REQ:
        if c not in spec.columns:
            raise Stop(f"指定CSVに列が無い: {c}")
    for c in set(NEW_REQ + ["slot", "source_tier", "source_record_ids"]):
        if c not in spec.columns:
            spec[c] = ""
    muns = {pre(m) for m in spec.municipality_id}
    if len(muns) != 1:
        raise Stop(f"指定CSVの自治体は1つだけ（このツールは1自治体専用）: {sorted(muns)}")
    mun = muns.pop()
    if mun not in mnames:
        raise Stop(f"スロット表に存在しない自治体: {mun}")
    for i, r in spec.iterrows():
        for c in ("audit_ref", "president_confirmation_ref"):
            if not r[c].strip():
                raise Stop(f"{c} が空（人が記入する。このツールは採番しない）: 行{i + 2}")
        if r["op"] not in ("SLOT", "RENAME", "ALIAS", "NEWASSET", "ADDRNOTE", "RELFIX", "CLEAR"):
            raise Stop(f"op が不正: {r['op']}")
        if r["op"] != "CLEAR" and not r["asset_id"].strip():
            raise Stop(f"asset_id が空（CLEAR 以外は必須）: 行{i + 2}")
        for c in ("address_original", "official_evidence_url", "audit_ref", "president_confirmation_ref"):
            if c in spec.columns and bad_note_text(r[c]):
                raise Stop(f"{c} に区切り文字 '|' または制御文字がある（notes が壊れる）: 行{i + 2}")
    dup_ops = spec[spec.op.isin(["RENAME", "ADDRNOTE", "RELFIX"])].duplicated(["op", "asset_id"], keep=False)
    if dup_ops.any():
        raise Stop("同じ資産に同じ操作（RENAME / ADDRNOTE / RELFIX）を 2 回指定している")

    names = None
    if a.measured_names:
        names = set()
        for p in a.measured_names:
            d = rd(Path(p))
            for c in ("candidate_text", "resource_text", "canonical_resource_name", "candidate_name"):
                if c in d.columns:
                    names |= set(d[c])

    def resolve(aid: str, name_hint: str = "") -> str:
        return new_asset_id(mun, aid[4:]) if aid.upper().startswith("NEW:") else aid

    problems = []
    now = a.now
    master2, alias2, rel2, slots2 = master.copy(), alias.copy(), rel.copy(), slots.copy()
    diff = []
    evid = lambda aid, ref: "EVID_REORDER_" + hashlib.sha1(f"{mun}|{aid}|{ref}".encode()).hexdigest()[:16].upper()

    # ---- 1. NEWASSET ----
    for _, r in spec[spec.op == "NEWASSET"].iterrows():
        nm = r["name"].strip()
        aid = resolve(r["asset_id"])
        if not r["asset_id"].upper().startswith("NEW:") or r["asset_id"][4:].strip() != nm:
            problems.append(f"NEWASSET の asset_id は NEW:<name> で name と一致させる: {r['asset_id']}")
            continue
        miss = [c for c in NEW_REQ if not r[c].strip()]
        if miss:
            problems.append(f"NEWASSET の必須項目が空 {nm}: {miss}")
            continue
        if r["address_municipality"].strip() != mnames[mun]:
            problems.append(f"{nm}: 住所の所在自治体が対象と一致しない: {r['address_municipality']} / {mnames[mun]}")
            continue
        if r["evidence_kind"].strip() not in ("APA_REASON", "APPEARANCE_CANDIDATE"):
            problems.append(f"{nm}: evidence_kind が不正")
            continue
        if names is not None and nm not in names:
            problems.append(f"{nm}: 測定で確認できた固有名詞にない")
            continue
        if (master2.asset_id == aid).any() or (master2.canonical_name_normalized == norm(nm)).any():
            problems.append(f"{nm}: 同じIDまたは正規名の資産が既にある")
            continue
        if ((alias2.alias == nm) & (alias2.alias_status == "ACTIVE")).any():
            problems.append(f"{nm}: 同じ表記の別名が既にある")
            continue
        eid = evid(aid, r["audit_ref"])
        row = {c: "" for c in master2.columns}
        row.update(asset_id=aid, canonical_name=nm, canonical_name_normalized=norm(nm), resource_type=r["new_resource_type"].strip(),
                   resource_subtype=r["new_resource_subtype"].strip(), primary_municipality_id=mun, verified_municipality_ids=mun,
                   verification_status="VERIFIED", asset_status="ACTIVE", first_source="AIV_RESOURCE_REORDER_TOOL_NEW_ASSET",
                   first_source_asset_id=aid, first_seen_measurement="APA_V1" if r["evidence_kind"].strip() == "APA_REASON" else "APPEARANCE",
                   last_verified_at=now[:10], merge_basis="MEASUREMENT_ORIGINAL_TEXT_AND_OFFICIAL_EVIDENCE", merge_confidence="HIGH",
                   created_at=now, updated_at=now,
                   notes=f"AUDITED_NEW_ASSET | audit={r['audit_ref']} | president={r['president_confirmation_ref']} | address={r['address_original']} | url={r['official_evidence_url']}")
        master2 = pd.concat([master2, pd.DataFrame([row])], ignore_index=True)
        diff.append(["master", mun, aid, "(新行)", "", f"{nm} type={row['resource_type']} subtype={row['resource_subtype']} primary={mun}", eid])
        rrow = {c: "" for c in rel2.columns}
        rrow.update(asset_id=aid, municipality_id=mun, relation_type="SELF_RESOURCE", verification_status="VERIFIED", is_primary="TRUE",
                    evidence_id=eid, relation_status="ACTIVE", original_asset_id=aid, original_relation_type="SELF_RESOURCE", updated_at=now,
                    notes=f"AUDITED_NEW_ASSET | audit={r['audit_ref']} | president={r['president_confirmation_ref']} | address={r['address_original']} | url={r['official_evidence_url']}")
        rel2 = pd.concat([rel2, pd.DataFrame([rrow])], ignore_index=True)
        diff.append(["relation", mun, aid, "(新行)", "", f"SELF_RESOURCE/ACTIVE municipality_id={mun}", eid])

    # ---- 1b. RELFIX（関係の訂正: REGIONAL_CONTEXT → SELF_RESOURCE。新しい SELF 行を追記し、旧行は SUPERSEDED）----
    relfix_assets = set()
    for _, r in spec[spec.op == "RELFIX"].iterrows():
        aid = r["asset_id"].strip()
        m = master2[master2.asset_id == aid]
        if len(m) != 1:
            problems.append(f"RELFIX: 資産IDがマスターに1件でない: {aid}")
            continue
        x = m.iloc[0]
        if x.asset_status != "ACTIVE" or x.verification_status != "VERIFIED":
            problems.append(f"RELFIX: ACTIVE/VERIFIED でない: {aid}")
            continue
        miss = [c for c in ("address_original", "address_municipality", "official_evidence_url", "evidence_kind") if not r[c].strip()]
        if miss:
            problems.append(f"RELFIX の必須項目が空 {x.canonical_name}: {miss}")
            continue
        if r["address_municipality"].strip() != mnames[mun]:
            problems.append(f"RELFIX {x.canonical_name}: 住所の所在自治体が対象と一致しない: {r['address_municipality']} / {mnames[mun]}")
            continue
        if r["evidence_kind"].strip() not in ("APA_REASON", "APPEARANCE_CANDIDATE"):
            problems.append(f"RELFIX {x.canonical_name}: evidence_kind が不正")
            continue
        # 同じ指定で RENAME する資産は、改名後の名称が測定で確認できていればよい（2026-12-12 承認。旧名が測定に出ない場合）
        renamed_to = {rr["asset_id"].strip(): rr["name"].strip() for _, rr in spec[spec.op == "RENAME"].iterrows()}
        if names is not None and x.canonical_name not in names and renamed_to.get(aid, "") not in names:
            problems.append(f"RELFIX {x.canonical_name}: 測定で確認できた固有名詞にない")
            continue
        cur_r = rel2[(rel2.asset_id == aid) & (rel2.municipality_id.map(rbare) == bare(mun)) & (rel2.relation_status == "ACTIVE")]
        if len(cur_r) != 1:
            problems.append(f"RELFIX: 対象自治体の有効な関係行が1件でない: {aid} {len(cur_r)}件")
            continue
        if cur_r.iloc[0].relation_type == "SELF_RESOURCE":
            problems.append(f"RELFIX: すでに有効な SELF_RESOURCE（訂正は不要）: {aid}")
            continue
        if cur_r.iloc[0].relation_type not in ("REGIONAL_CONTEXT", "BROAD_AREA"):   # 2026-11-27 D-090: 山・川・渓谷の BROAD_AREA も訂正対象
            problems.append(f"RELFIX: REGIONAL_CONTEXT / BROAD_AREA 以外（{cur_r.iloc[0].relation_type}）は対象外: {aid}")
            continue
        eid = evid(aid, r["audit_ref"])
        i = cur_r.index[0]
        old_notes = rel2.loc[i, "notes"]
        rel2.loc[i, "relation_status"] = "SUPERSEDED"
        rel2.loc[i, "notes"] = old_notes + f" | SUPERSEDED_BY={eid}"
        diff.append(["relation", mun, aid, "relation_status(旧行)", "ACTIVE", "SUPERSEDED", f"旧行 relation_type={rel2.loc[i, 'relation_type']}"])
        diff.append(["relation", mun, aid, "notes(旧行)", old_notes, rel2.loc[i, "notes"], ""])
        nrow = {c: "" for c in rel2.columns}
        nrow.update(asset_id=aid, municipality_id=cur_r.iloc[0].municipality_id, relation_type="SELF_RESOURCE", verification_status="VERIFIED", is_primary="TRUE",
                    evidence_id=eid, relation_status="ACTIVE", original_asset_id=aid, original_relation_type="SELF_RESOURCE", updated_at=now,
                    notes=f"AUDITED_RELFIX | audit={r['audit_ref']} | president={r['president_confirmation_ref']} | address={r['address_original']} | url={r['official_evidence_url']}")
        rel2 = pd.concat([rel2, pd.DataFrame([nrow])], ignore_index=True)
        diff.append(["relation", mun, aid, "(新行)", "", f"SELF_RESOURCE/ACTIVE municipality_id={nrow['municipality_id']}", eid])
        relfix_assets.add(aid)

    # ---- 2. RENAME（ID維持・旧名を別名へ）----
    renamed = {}
    for _, r in spec[spec.op == "RENAME"].iterrows():
        aid, new = r["asset_id"].strip(), r["name"].strip()
        m = master2[master2.asset_id == aid]
        if len(m) != 1:
            problems.append(f"RENAME: 資産IDがマスターに1件でない: {aid}")
            continue
        x = m.iloc[0]
        if x.asset_status != "ACTIVE" or x.verification_status != "VERIFIED":
            problems.append(f"RENAME: ACTIVE/VERIFIED でない: {aid}")
            continue
        vm = {pre(v) for v in x.verified_municipality_ids.replace("|", ";").split(";") if v} | {pre(x.primary_municipality_id)}
        if vm != {mun}:
            problems.append(f"RENAME: 他の自治体にも属する資産は対象外（影響が広い）: {aid} {sorted(vm)}")
            continue
        if not new or norm(new) == x.canonical_name_normalized:
            problems.append(f"RENAME: 新しい名称が空または同一: {aid}")
            continue
        if ((master2.canonical_name_normalized == norm(new)) & (master2.asset_id != aid)).any():
            problems.append(f"RENAME: 新しい名称が他の資産の正規名と同一: {new}")
            continue
        if ((alias2.alias == new) & (alias2.alias_status == "ACTIVE") & (alias2.asset_id != aid)).any():
            problems.append(f"RENAME: 新しい名称が他の資産の有効な別名: {new}")
            continue
        other = slots2[(slots2.common_asset_id == aid) & (slots2.municipality_id != mun)]
        if len(other):
            problems.append(f"RENAME: 他の自治体の枠にこの資産がある: {sorted(set(other.municipality_id))}")
            continue
        old = x.canonical_name
        i = m.index[0]
        master2.loc[i, "canonical_name"] = new
        master2.loc[i, "canonical_name_normalized"] = norm(new)
        master2.loc[i, "updated_at"] = now
        master2.loc[i, "notes"] = x.notes + f" | RENAMED_FROM={old} | audit={r['audit_ref']} | president={r['president_confirmation_ref']}"
        diff.append(["master", mun, aid, "canonical_name", old, new, f"audit={r['audit_ref']}"])
        diff.append(["master", mun, aid, "canonical_name_normalized", x.canonical_name_normalized, norm(new), ""])
        diff.append(["master", mun, aid, "notes", x.notes, master2.loc[i, "notes"], ""])
        renamed[aid] = (old, new)
        for si in slots2[slots2.common_asset_id == aid].index:   # 枠の名称も同時に直す（M2）
            if slots2.loc[si, "canonical_name"] != new:
                diff.append(["slot", mun, aid, f"display_slot={slots2.loc[si, 'display_slot']}:canonical_name", slots2.loc[si, "canonical_name"], new, f"audit={r['audit_ref']}"])
                slots2.loc[si, "canonical_name"] = new
        if not ((alias2.alias == old) & (alias2.asset_id == aid) & (alias2.alias_status == "ACTIVE")).any():
            row = {c: "" for c in alias2.columns}
            row.update(asset_id=aid, alias=old, alias_scope="MUNICIPALITY", municipality_id=mun, context_rule="resolved_single_canonical",
                       verification_status="VERIFIED", source="AIV_RESOURCE_REORDER_TOOL", alias_status="ACTIVE", original_asset_id=aid,
                       original_alias_scope="MUNICIPALITY", created_at=now, updated_at=now,
                       notes=f"RENAME_OLD_NAME | audit={r['audit_ref']} | president={r['president_confirmation_ref']}")
            alias2 = pd.concat([alias2, pd.DataFrame([row])], ignore_index=True)
            diff.append(["alias", mun, aid, "(新行)", "", f"{old} municipality_id={mun} scope=MUNICIPALITY（改名前の名称）", ""])

    # ---- 2b. ADDRNOTE（既存資産の住所注記の置き換え。notes の address= の部分だけ）----
    addr_assets = set()
    for _, r in spec[spec.op == "ADDRNOTE"].iterrows():
        aid, new = r["asset_id"].strip(), r["address_original"].strip()
        m = master2[master2.asset_id == aid]
        if len(m) != 1:
            problems.append(f"ADDRNOTE: 資産IDがマスターに1件でない: {aid}")
            continue
        x = m.iloc[0]
        if x.asset_status != "ACTIVE" or x.verification_status != "VERIFIED":
            problems.append(f"ADDRNOTE: ACTIVE/VERIFIED でない: {aid}")
            continue
        vm = {pre(v) for v in x.verified_municipality_ids.replace("|", ";").split(";") if v} | {pre(x.primary_municipality_id)}
        if vm != {mun}:
            problems.append(f"ADDRNOTE: 他の自治体にも属する資産は対象外: {aid} {sorted(vm)}")
            continue
        if not new or " | " in new:
            problems.append(f"ADDRNOTE: 新しい住所注記が空、または区切り ' | ' を含む: {aid}")
            continue
        segs = x.notes.split(" | ")
        k = [j for j, g in enumerate(segs) if g.startswith("address=")]
        if len(k) != 1:
            problems.append(f"ADDRNOTE: master の notes に address= が1つだけ無い: {aid}")
            continue
        old = segs[k[0]][len("address="):]
        if old == new:
            problems.append(f"ADDRNOTE: 新しい住所注記が現行と同一: {aid}")
            continue
        trail = f"ADDRESS_NOTE_UPDATED | prev_address={old} | audit={r['audit_ref']} | president={r['president_confirmation_ref']}"
        i = m.index[0]
        segs[k[0]] = f"address={new}"
        master2.loc[i, "notes"] = " | ".join(segs) + " | " + trail
        master2.loc[i, "updated_at"] = now
        diff.append(["master", mun, aid, "notes", x.notes, master2.loc[i, "notes"], f"audit={r['audit_ref']}"])
        diff.append(["master", mun, aid, "updated_at", x.updated_at, now, ""])
        rr = rel2[(rel2.asset_id == aid) & (rel2.municipality_id.map(rbare) == bare(mun)) & (rel2.relation_status == "ACTIVE")]
        if len(rr) != 1:
            problems.append(f"ADDRNOTE: 有効な relation 行が1件でない: {aid} {len(rr)}件")
            continue
        j = rr.index[0]
        rsegs = rr.iloc[0].notes.split(" | ")
        rk = [q for q, g in enumerate(rsegs) if g.startswith("address=")]
        if len(rk) != 1:
            problems.append(f"ADDRNOTE: relation の notes に address= が1つだけ無い: {aid}")
            continue
        rsegs[rk[0]] = f"address={new}"
        rold = rr.iloc[0].notes
        rel2.loc[j, "notes"] = " | ".join(rsegs) + " | " + trail
        rel2.loc[j, "updated_at"] = now
        diff.append(["relation", mun, aid, "notes", rold, rel2.loc[j, "notes"], f"audit={r['audit_ref']}"])
        diff.append(["relation", mun, aid, "updated_at", rr.iloc[0].updated_at, now, ""])
        addr_assets.add(aid)

    # ---- 3. ALIAS ----
    for _, r in spec[spec.op == "ALIAS"].iterrows():
        aid, al = resolve(r["asset_id"]), r["name"].strip()
        ma = master2[master2.asset_id == aid]
        if len(ma) != 1:
            problems.append(f"ALIAS: 資産IDがマスターに1件でない: {aid}")
            continue
        if ma.iloc[0].asset_status != "ACTIVE":
            problems.append(f"ALIAS: ACTIVE でない資産: {aid}")
            continue
        vm_a = {pre(v) for v in ma.iloc[0].verified_municipality_ids.replace("|", ";").split(";") if v} | {pre(ma.iloc[0].primary_municipality_id)}
        if mun not in vm_a:
            problems.append(f"ALIAS: 対象自治体に属さない資産: {aid} {sorted(vm_a)}")
            continue
        if not al or norm(al) == ma.iloc[0].canonical_name_normalized:
            problems.append(f"ALIAS: 別名が空または正規名と同一: {al}")
            continue
        if ((master2.canonical_name_normalized == norm(al)) & (master2.asset_id != aid)).any():
            problems.append(f"ALIAS: 別名が他の資産の正規名と同一: {al}")
            continue
        ex = alias2[(alias2.alias == al) & (alias2.alias_status == "ACTIVE")]
        if len(ex[ex.asset_id != aid]):
            problems.append(f"ALIAS: 別名が既に別の資産へ紐づいている: {al}")
            continue
        if len(ex[ex.asset_id == aid]):
            continue
        row = {c: "" for c in alias2.columns}
        row.update(asset_id=aid, alias=al, alias_scope="MUNICIPALITY", municipality_id=mun, context_rule="resolved_single_canonical",
                   verification_status="VERIFIED", source="AIV_RESOURCE_REORDER_TOOL", alias_status="ACTIVE", original_asset_id=aid,
                   original_alias_scope="MUNICIPALITY", created_at=now, updated_at=now,
                   notes=f"AUDITED_APPEND | audit={r['audit_ref']} | president={r['president_confirmation_ref']}")
        alias2 = pd.concat([alias2, pd.DataFrame([row])], ignore_index=True)
        diff.append(["alias", mun, aid, "(新行)", "", f"{al} municipality_id={mun} scope=MUNICIPALITY", ""])

    # ---- 4. SLOT（最終状態を全枠指定）----
    cur = slots[slots.municipality_id == mun].copy()
    cur["_n"] = cur.display_slot.astype(int)
    cur = cur.sort_values("_n")
    want = spec[spec.op == "SLOT"].copy()
    clr = spec[spec.op == "CLEAR"].copy()
    if len(want) or len(clr):
        try:
            want["_n"] = want.slot.astype(int)
            clr["_n"] = clr.slot.astype(int)
        except ValueError:
            raise Stop("slot は整数で指定する")
        spec_n = sorted(list(want._n) + list(clr._n))
        filled_n = sorted(int(n) for n, a in zip(cur._n, cur.common_asset_id) if a != "")
        if len(spec_n) != len(set(spec_n)):
            problems.append(f"SLOT/CLEAR: 同じ枠を複数回指定している（指定 {spec_n}）")
        if not set(filled_n) <= set(spec_n) or not set(spec_n) <= set(cur._n):
            problems.append(f"SLOT/CLEAR: 埋まっている枠は全て指定し、存在しない枠は指定しない（埋まっている枠 {filled_n} / 指定 {spec_n}）")
        cur_n = set(cur._n)
        if want.asset_id.map(resolve).duplicated().any():
            problems.append("SLOT: 同じ資産を複数の枠に指定している")
        for _, r in want.sort_values("_n").iterrows():
            aid = resolve(r["asset_id"])
            ma = master2[master2.asset_id == aid]
            if len(ma) != 1:
                problems.append(f"SLOT {r['_n']}: 資産IDがマスターに1件でない: {aid}")
                continue
            x = ma.iloc[0]
            if x.asset_status != "ACTIVE" or x.verification_status != "VERIFIED":
                problems.append(f"SLOT {r['_n']}: ACTIVE/VERIFIED でない: {aid}")
                continue
            act = rel2[(rel2.asset_id == aid) & (rel2.municipality_id.map(rbare) == bare(mun)) & (rel2.relation_status == "ACTIVE")]
            if not (act.relation_type == "SELF_RESOURCE").any():
                problems.append(f"SLOT {r['_n']}: 対象自治体との有効な SELF_RESOURCE 関係が無い: {aid}")
                continue
            idx = cur[cur.common_asset_id == aid]
            n = int(r["_n"])
            if n not in cur_n:
                problems.append(f"SLOT: 存在しない枠番号 {n}")
                continue
            slot_idx = slots2[(slots2.municipality_id == mun) & (slots2.display_slot == str(n))].index[0]
            if len(idx):
                row = idx.iloc[0].drop(labels=["_n"]).to_dict()
                # 出典の段階の変更（2026-12-12 承認）: 指定があり、現行と違うときだけ。source_record_ids が必要。指定が空なら従来どおり変えない
                new_tier = r["source_tier"].strip()
                if new_tier and new_tier != row["source_tier"]:
                    if new_tier not in TIERS:
                        problems.append(f"SLOT {n}: source_tier が不正: {new_tier}")
                        continue
                    if not r["source_record_ids"].strip():
                        problems.append(f"SLOT {n}: 出典の段階を変えるには source_record_ids が必要: {aid}")
                        continue
                    row.update(source_tier=new_tier, source_namespace="apa.reason" if new_tier == "APA_RESOURCE" else "appearance.candidate",
                               source_record_id=r["source_record_ids"].strip(),
                               apa_source_information="APA_REASON_EVIDENCE_REVIEW" if new_tier == "APA_RESOURCE" else "",
                               promotion_reason="MEASUREMENT_BACKED_REORDER")
            else:
                if r["source_tier"].strip() not in TIERS:
                    problems.append(f"SLOT {n}: 新しく枠に入れる資産は source_tier の指定が必要: {aid}")
                    continue
                if not r["source_record_ids"].strip():
                    problems.append(f"SLOT {n}: 新しく枠に入れる資産は source_record_ids が必要: {aid}")
                    continue
                tier = r["source_tier"].strip()
                ns = "apa.reason" if tier == "APA_RESOURCE" else "appearance.candidate"
                row = {c: "" for c in SLOT_COLS}
                row.update(municipality_id=mun, municipality_name=mnames[mun], common_asset_id=aid, canonical_name=x.canonical_name,
                           source_tier=tier, source_namespace=ns, source_record_id=r["source_record_ids"].strip(),
                           apa_source_information="APA_REASON_EVIDENCE_REVIEW" if tier == "APA_RESOURCE" else "",
                           dedup_reason="UNIQUE_COMMON_ID", promotion_reason="MEASUREMENT_BACKED_REORDER", resource_scope="LOCAL",
                           relation_type="SELF_RESOURCE", relation_status="ACTIVE", relation_evidence_id=act.iloc[0].evidence_id,
                           verification_status="VERIFIED", asset_status="ACTIVE")
            row["display_slot"] = str(n)
            row["canonical_name"] = x.canonical_name  # 改名を反映
            old_row = slots2.loc[slot_idx].to_dict()
            for c in SLOT_COLS:
                slots2.loc[slot_idx, c] = row[c]
                if str(old_row[c]) != str(row[c]):
                    diff.append(["slot", mun, aid, f"display_slot={n}:{c}", old_row[c], row[c], f"audit={r['audit_ref']}"])
        for _, r in clr.sort_values("_n").iterrows():
            n = int(r["_n"])
            if n not in cur_n:
                problems.append(f"CLEAR: 存在しない枠番号 {n}")
                continue
            slot_idx = slots2[(slots2.municipality_id == mun) & (slots2.display_slot == str(n))].index[0]
            old_row = slots2.loc[slot_idx].to_dict()
            if old_row["common_asset_id"] == "":
                problems.append(f"CLEAR: 枠 {n} はすでに空")
                continue
            row = {c: "" for c in SLOT_COLS}
            row.update(municipality_id=mun, municipality_name=mnames[mun], display_slot=str(n), promotion_reason="NO_ELIGIBLE_CANDIDATE")
            for c in SLOT_COLS:
                slots2.loc[slot_idx, c] = row[c]
                if str(old_row[c]) != str(row[c]):
                    diff.append(["slot", mun, old_row["common_asset_id"], f"display_slot={n}:{c}", old_row[c], row[c], f"audit={r['audit_ref']} CLEAR"])
        fin = slots2[slots2.municipality_id == mun].assign(_n=lambda d: d.display_slot.astype(int)).sort_values("_n")
        flags = [x != "" for x in fin.common_asset_id]
        if flags != sorted(flags, reverse=True):
            problems.append("SLOT/CLEAR: 埋まった枠が先頭から連続していない")
    # 枠にない資産の改名は、他の枠に影響しないことを回帰で確認する

    # ---- 回帰検査 ----
    chk = {}
    chk["municipalities"] = int(slots2.municipality_id.nunique())
    chk["slot_rows"] = len(slots2)
    chk["slot_rows_same_as_baseline"] = len(slots2) == len(slots)
    chk["dup_asset_within_municipality"] = int(slots2[slots2.common_asset_id != ""].duplicated(["municipality_id", "common_asset_id"]).sum())
    ch = slots2[SLOT_COLS].compare(slots[SLOT_COLS]) if chk["slot_rows_same_as_baseline"] else None
    chm = sorted(set(slots2.loc[ch.index, "municipality_id"])) if ch is not None and len(ch) else []
    chk["changed_municipalities"] = chm
    chk["changed_outside_target"] = [m for m in chm if m != mun]
    nb = slots2[slots2.common_asset_id != ""]
    chk["non_self_slots"] = int((nb.relation_type != "SELF_RESOURCE").sum())
    chk["baseline_non_self_slots"] = int((slots[slots.common_asset_id != ""].relation_type != "SELF_RESOURCE").sum())
    # 対象自治体以外の非 SELF 枠は変わらない。対象自治体の非 SELF 枠は増えない（SELF の資産に入れ替えたり空にしたりして減るのは可）
    nb_out, base_out = nb[nb.municipality_id != mun], slots[(slots.common_asset_id != "") & (slots.municipality_id != mun)]
    chk["non_self_outside_target_same"] = int((nb_out.relation_type != "SELF_RESOURCE").sum()) == int((base_out.relation_type != "SELF_RESOURCE").sum())
    nb_t, base_t = nb[nb.municipality_id == mun], slots[(slots.common_asset_id != "") & (slots.municipality_id == mun)]
    chk["target_non_self_slots_not_increased"] = int((nb_t.relation_type != "SELF_RESOURCE").sum()) <= int((base_t.relation_type != "SELF_RESOURCE").sum())
    tier_rank = {t: i for i, t in enumerate(TIERS)}
    t = slots2[slots2.municipality_id == mun].assign(_n=lambda d: d.display_slot.astype(int)).sort_values("_n")
    tt = [tier_rank[x] for x in t.source_tier if x in tier_rank]
    chk["target_tier_order_monotone"] = tt == sorted(tt)
    chk["target_slots_filled"] = int((t.common_asset_id != "").sum())
    chk["master_old_rows_changed_only_rename"] = bool(
        master2.iloc[: len(master)].drop(columns=["canonical_name", "canonical_name_normalized", "updated_at", "notes"]).equals(
            master.drop(columns=["canonical_name", "canonical_name_normalized", "updated_at", "notes"]))
        and set(master2.iloc[: len(master)].loc[~master2.iloc[: len(master)].eq(master).all(axis=1), "asset_id"]) <= set(renamed) | addr_assets)
    chk["master_dup_ids"] = int(master2.asset_id.duplicated().sum())
    chk["master_dup_names"] = int(master2.canonical_name_normalized.duplicated().sum() - master.canonical_name_normalized.duplicated().sum())
    chk["alias_old_rows_identical"] = bool(alias2.iloc[: len(alias)].equals(alias))
    rcols = [c for c in rel.columns if c not in ("notes", "updated_at")]
    rold = rel2.iloc[: len(rel)]
    fixrow = rold.asset_id.isin(relfix_assets) & (rold.municipality_id.map(rbare) == bare(mun))   # RELFIX の旧行（状態と notes だけ変わってよい）
    rcols_fix = [c for c in rcols if c != "relation_status"]
    chk["relation_old_rows_identical"] = bool(rold.loc[~fixrow, rcols].equals(rel.loc[~fixrow, rcols])
                                              and rold.loc[fixrow, rcols_fix].equals(rel.loc[fixrow, rcols_fix])
                                              and set(rold.loc[~rold.eq(rel).all(axis=1), "asset_id"]) <= (addr_assets | relfix_assets))
    # 指定した資産以外の行が master / relation / alias で変わっていない（新規行を含む）。aiv_release_build.py が確認する項目
    spec_assets = {resolve(x) for x in spec.asset_id}
    outside = set()
    for new_df, old_df, nm_ in ((master2, master, "master"), (rel2, rel, "relation"), (alias2, alias, "alias")):
        oldpart = new_df.iloc[: len(old_df)]
        outside |= {f"{nm_}:{a_}" for a_ in oldpart.loc[~oldpart.eq(old_df).all(axis=1), "asset_id"] if a_ not in spec_assets}
        outside |= {f"{nm_}:{a_}" for a_ in new_df.iloc[len(old_df):]["asset_id"] if a_ not in spec_assets}
    chk["changed_outside_spec"] = sorted(outside)
    chk["alias_active_conflicts"] = int(alias2[alias2.alias_status == "ACTIVE"].duplicated(["alias", "municipality_id"]).sum())
    chk["problems"] = len(problems)
    chk["baseline_unchanged"] = {k: sha(p) for k, p in f.items()} == before
    passed = (not problems and chk["dup_asset_within_municipality"] == 0 and not chk["changed_outside_target"]
              and chk["slot_rows_same_as_baseline"] and chk["non_self_outside_target_same"] and chk["target_non_self_slots_not_increased"]
              and not chk["changed_outside_spec"] and chk["target_tier_order_monotone"] and chk["master_old_rows_changed_only_rename"] and chk["master_dup_ids"] == 0
              and chk["master_dup_names"] == 0 and chk["alias_old_rows_identical"] and chk["relation_old_rows_identical"]
              and chk["baseline_unchanged"])

    # 改名の影響: canonical_name（旧名）を参照している他の自治体の枠・出力
    impact = []
    for aid, (old, new) in renamed.items():
        for _, s in slots[slots.canonical_name == old].iterrows():
            impact.append({"asset_id": aid, "old_name": old, "new_name": new, "municipality_id": s.municipality_id, "display_slot": s.display_slot})

    tmp_stage.mkdir(parents=True)   # 作業用の名前で書き、最後に stage-root へ改名する（途中で失敗しても stage-root は作られない）
    ver = a.version.replace(".", "_")

    def wr(name, df):
        df.to_csv(tmp_stage / name, index=False, encoding="utf-8-sig", lineterminator="\n")

    wr(f"common_tourism_asset_master_{ver}_stage.csv", master2)
    wr(f"common_asset_municipality_relation_{ver}_stage.csv", rel2)
    wr(f"common_tourism_asset_alias_{ver}_stage.csv", alias2)
    wr(f"diagnostic_selector_v{ver}_formal_slots_stage.csv", slots2[SLOT_COLS])
    with (tmp_stage / "expected_diff.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["file", "municipality_id", "asset_id", "field", "before", "after", "note"])
        w.writerows(diff)
    wr("unadopted.csv", pd.DataFrame({"reasons": problems}) if problems else pd.DataFrame(columns=["reasons"]))
    wr("rename_impact.csv", pd.DataFrame(impact) if impact else pd.DataFrame(columns=["asset_id", "old_name", "new_name", "municipality_id", "display_slot"]))
    summary = {"version": a.version, "now": a.now, "status": "PASS" if passed else "FAIL", "target": mun, "checks": chk, "problems": problems,
               "diff_rows": len(diff), "baseline_sha256": before,
               "note": "stageのみ。expected_diff.csv を人が全件確認し承認するまで次へ進まない。正式ポインタ・Gate・PPTXは未変更。"}
    (tmp_stage / "validation.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    man = {p.name: sha(p) for p in sorted(tmp_stage.iterdir()) if p.name != "manifest.json"}
    (tmp_stage / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_stage.rename(stage)
    print(json.dumps({"status": summary["status"], "diff_rows": len(diff), "problems": problems, "stage": str(stage)}, ensure_ascii=False))
    print("STOP: expected_diff.csv の全件確認と承認が必要（このツールは承認を判断しない）")
    if not passed:
        sys.exit(2)


if __name__ == "__main__":
    try:
        main()
    except Stop as e:
        print("STOP:", e)
        sys.exit(1)
