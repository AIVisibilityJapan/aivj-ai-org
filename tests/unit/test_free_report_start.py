"""aiv_free_report_start.py の試験（実データには触れない）。沼津市で起きた誤り（判定語・ref_gate の欠け・run フォルダの古い複製）の再発防止。"""
import csv, importlib.util, json
from pathlib import Path
import pytest

SRC = Path(__file__).resolve().parents[2] / "scripts" / "aiv_free_report_start.py"
spec = importlib.util.spec_from_file_location("start", SRC)
st = importlib.util.module_from_spec(spec); spec.loader.exec_module(st)

GATE = [{"municipality_id": "MUNI_222038", "report_generation_allowed": "FALSE", "preflight_result": "REPORT_RESOURCE_PREFLIGHT_BLOCKED"},
        {"municipality_id": "MUNI_262102", "report_generation_allowed": "TRUE", "preflight_result": "PASS"}]


def led(j="採用", ref="A"):
    return [{"municipality_id": "222038", "candidate_name": "沼津港", "candidate_origin": "x", "existence_status": "確認済み", "address_original": "a",
             "address_municipality": "沼津市", "source": "s", "measured_noun_match": "あり", "judgment": j, "reason": "r", "audit_ref": ref}]


def test_refs_gate_target_gets_ref_gate_and_dash3():
    r = st.make_refs(["MUNI_222038"], "20261130", GATE)
    assert r == [["MUNI_222038", "2026第1回3Q-222038-20261130", "2026第1回3Q-222038-20261130-2", "2026第1回3Q-222038-20261130-3"]]


def test_refs_no_gate_target_switch_dash2_and_empty_ref_gate():
    r = st.make_refs(["262102"], "20261130", GATE)
    assert r == [["MUNI_262102", "2026第1回3Q-262102-20261130", "", "2026第1回3Q-262102-20261130-2"]]


def test_refs_stop_on_used_ref_and_bad_date_and_unknown_muni():
    with pytest.raises(st.Stop):
        st.make_refs(["222038"], "20261130", GATE, used_refs={"2026第1回3Q-222038-20261130-2"})
    with pytest.raises(st.Stop):
        st.make_refs(["222038"], "2026-11-30", GATE)
    with pytest.raises(st.Stop):
        st.make_refs(["999999"], "20261130", GATE)


def test_ledger_rejects_invalid_judgment_word():
    cols = st.LEDGER_COLS
    assert st.check_ledger(led("採用"), cols) == []
    p = st.check_ledger(led("採用（別名）"), cols)
    assert len(p) == 1 and "判定が不正" in p[0]
    assert any("要確認" in x for x in st.check_ledger(led("要確認"), cols))


def test_ledger_missing_audit_ref_and_pipe_and_dup_and_missing_cols():
    cols = st.LEDGER_COLS
    assert any("audit_ref" in x for x in st.check_ledger(led(ref=""), cols))
    rows = led(); rows[0]["reason"] = "a|b"
    assert any("'|'" in x for x in st.check_ledger(rows, cols))
    assert any("重複" in x for x in st.check_ledger(led() + led(), cols))
    assert "必須列" in st.check_ledger(led(), cols[:-1])[0]


def test_check_refs_requires_ref_gate_for_gate_targets():
    rows = [{"municipality_id": "MUNI_222038", "ref1": "2026第1回3Q-222038-20261130", "ref_gate": "", "ref_switch": "2026第1回3Q-222038-20261130-3"}]
    p = st.check_refs(rows, GATE, ["MUNI_222038"])
    assert any("ref_gate" in x for x in p)
    rows[0]["ref_gate"] = "2026第1回3Q-222038-20261130-2"
    assert st.check_refs(rows, GATE, ["MUNI_222038"]) == []
    assert st.check_refs([], GATE, ["MUNI_222038"])  # 行なし


def make_repo(tmp_path, with_stale=False):
    root = tmp_path
    run = "20261130_t"
    rd = root / "データ/private/06-STEP4作業/資源確認/一括" / run; rd.mkdir(parents=True)
    ex = root / "データ/private/06-STEP4作業/資源確認/出力/候補抽出_沼津市_x"; ex.mkdir(parents=True)
    (ex / "01.csv").write_text("a", encoding="utf-8")
    gate = root / "gate.csv"
    with gate.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(GATE[0])); w.writeheader(); w.writerows(GATE)
    for n in ("master", "selector", "alias", "relation"):
        (root / f"{n}.csv").write_text(n, encoding="utf-8")
    state = {"run_name": "t", "versions": {"selector": "1.5.65", "gate": "1.1.23"}, "extract_dirs": {"沼津市": str(ex)},
             "files": {k: str(root / f"{k}.csv") for k in ("master", "selector", "alias", "relation")} | {"gate": str(gate)}}
    (rd / "state.json").write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    (root / "データ/private/06-STEP4作業/資源確認/追記指定").mkdir(parents=True)
    return root, run


class A:  # 引数の代用
    def __init__(self, **k): self.__dict__.update(k)


def test_refs_writes_both_places_and_replaces_stale_run_copy(tmp_path):
    root, run = make_repo(tmp_path)
    rd = root / "データ/private/06-STEP4作業/資源確認/一括" / run
    # 古い複製（ref_gate が空）
    (rd / "承認番号.csv").write_text("municipality_id,ref1,ref_gate,ref_switch\nMUNI_222038,2026第1回3Q-222038-20261130,,2026第1回3Q-222038-20261130-2\n", encoding="utf-8-sig")
    st.cmd_refs(root, A(run=run, muni_id=["MUNI_222038"], date="20261130"))
    spec = root / "データ/private/06-STEP4作業/資源確認/追記指定/承認番号_t.csv"
    assert st.read_csv(spec)[1] == st.read_csv(rd / "承認番号.csv")[1]
    assert st.read_csv(rd / "承認番号.csv")[1][0]["ref_gate"].endswith("-2")
    assert (rd / "承認番号.旧1.csv").exists()   # 削除せず退避
    # 同じ内容で再実行しても失敗しない
    st.cmd_refs(root, A(run=run, muni_id=["MUNI_222038"], date="20261130"))


def test_check_detects_mismatch_between_spec_and_run_copy(tmp_path, capsys):
    root, run = make_repo(tmp_path)
    rd = root / "データ/private/06-STEP4作業/資源確認/一括" / run
    st.cmd_refs(root, A(run=run, muni_id=["MUNI_222038"], date="20261130"))
    ledger = root / "l.csv"
    with ledger.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(led()[0])); w.writeheader(); w.writerows(led())
    st.cmd_check(root, A(run=run, ledger=str(ledger)))
    (rd / "承認番号.csv").write_text("municipality_id,ref1,ref_gate,ref_switch\nMUNI_222038,2026第1回3Q-222038-20261130,,2026第1回3Q-222038-20261130-3\n", encoding="utf-8-sig")
    with pytest.raises(st.Stop):
        st.cmd_check(root, A(run=run, ledger=str(ledger)))
    assert "一致しません" in capsys.readouterr().out


def _fake_current(root, ver):
    files = {k: root / f"{k}.csv" for k in ("master", "selector", "alias", "relation", "gate")}
    return lambda r, fr=None: (files, ver)


def test_inputs_copies_current_files_to_flat_folder_and_is_idempotent(tmp_path, monkeypatch):
    root, run = make_repo(tmp_path)
    monkeypatch.setattr(st, "current_inputs", _fake_current(root, {"selector": "1.5.65", "gate": "1.1.23"}))
    d, n = st.do_inputs(root, run)
    assert n == 5 and (d / "master.csv").exists() and (d / "gate.csv").exists()
    assert d.parent == root / "データ/private/06-STEP4作業/資源確認"          # 一時保存は使わない
    assert "一時保存" not in str(d)
    assert len(d.relative_to(root).parts) <= 5                              # 浅い（取り込みの深さ制限に収まる）
    assert st.do_inputs(root, run)[1] == 0


def test_inputs_uses_current_version_not_run_creation_version(tmp_path, monkeypatch, capsys):
    """層 D(2): run 作成時の版（state.json）ではなく、いまの現行ポインタの版でフォルダを作る。"""
    root, run = make_repo(tmp_path)   # state.json は selector 1.5.65 / Gate 1.1.23
    monkeypatch.setattr(st, "current_inputs", _fake_current(root, {"selector": "1.5.68", "gate": "1.1.26"}))
    d, n = st.do_inputs(root, run)
    assert d.name == "入力_現行1_5_68_Gate1_1_26"
    assert "1.5.65" in capsys.readouterr().out    # 版が違うことを知らせる
