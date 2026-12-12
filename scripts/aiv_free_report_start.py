#!/usr/bin/env python3
"""無償レポート作成の「起動・点検」補助。毎回の自治体で繰り返す手作業を 1 コマンドにする。
設計の背景: 判断ログ D-097（沼津市で起きた誤りの再発防止）。既存ツール（aiv_free_report_pipeline.py など）は変更しない。

  py scripts\\aiv_free_report_start.py start --run-name 静岡県沼津市 --muni 沼津市:静岡県 [--muni …]
      正式ルートの解決・候補抽出（pipeline prepare を呼ぶ）→ 現行の入力ファイルを、既存の形式の浅いフォルダ
      `資源確認/入力_現行{selector版}_Gate{Gate版}/` にコピー（Claude が深い正式ルートを読めないため）。一時保存は使わない（D-106）。
  py scripts\\aiv_free_report_start.py refs --run 実行ID --muni-id MUNI_222038 [--muni-id …] --date 20261130
      承認番号.csv を作る（確認①=基本、Gate 解除=-2、切替=-3。Gate 解除が無い自治体は切替=-2）。
      追記指定フォルダと run フォルダの両方に、同じ内容で書く。承認台帳に同じ番号があれば止まる。
  py scripts\\aiv_free_report_start.py check --run 実行ID --ledger 台帳.csv
      stage の前の点検（台帳の判定語・必須列・承認番号の形式と Gate 解除の列・run フォルダとの一致）。
  py scripts\\aiv_free_report_start.py inputs --run 実行ID
      現行の入力ファイルのコピーだけをやり直す（既にあれば何もしない）。
  py scripts\\aiv_free_report_start.py ready --run 実行ID --muni-id … --date 20261204 --ledger 台帳.csv [--candidates … --append-spec|--reorder-spec … --measured …]
      refs → check → stage を続けて実行する（設計案 §11・D-151）。どこかで止まったらそこで止まる。stage 済みなら「完了済み」と表示して終わる。
      確認①②（approve1・approve2）は含まない。

ファイルは Python で UTF-8（BOM 付き）に書く（PowerShell の .NET 相対パス問題を避ける）。削除・上書きはしない（承認番号.csv は同一内容のときだけ置き換え可）。
"""
from __future__ import annotations
import argparse, csv, datetime, importlib.util, json, re, shutil, subprocess, sys
from pathlib import Path

JST = datetime.timezone(datetime.timedelta(hours=9))
def _gate_ledger_rules():
    """正本は aiv_gate_ledger_check.py（判定語・必須列）。読めないときは同じ値の写しを使う。"""
    try:
        p = Path(__file__).resolve().parent / "aiv_gate_ledger_check.py"
        spec = importlib.util.spec_from_file_location("aiv_gate_ledger_check", p)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        return set(m.JUDGMENTS), list(m.REQUIRED)
    except Exception:
        return {"採用", "不採用", "今回不使用", "要確認"}, ["municipality_id", "candidate_name", "existence_status", "address_municipality", "judgment", "audit_ref"]


VALID_JUDGMENTS, LEDGER_COLS = _gate_ledger_rules()
REF_RE = re.compile(r"^2026第\d+回\dQ-\d{6}-\d{8}(-\d+)?$")
REFS_COLS = ["municipality_id", "ref1", "ref_gate", "ref_switch"]
CURRENT_KEYS = ("gate", "selector", "master", "alias", "relation")


class Stop(Exception):
    pass


def root_of(a) -> Path:
    return Path(a.repo_root).resolve() if a.repo_root else Path(__file__).resolve().parent.parent


def load_pipeline(root: Path):
    p = Path(__file__).resolve().parent / "aiv_free_report_pipeline.py"
    spec = importlib.util.spec_from_file_location("aiv_pipe", p)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def read_csv(p: Path):
    with Path(p).open(encoding="utf-8-sig", newline="") as f:
        r = csv.DictReader(f)
        return list(r.fieldnames or []), list(r)


def write_csv_new(p: Path, cols, rows, overwrite_same=False):
    p = Path(p)
    text_rows = [list(cols)] + [list(r) for r in rows]
    if p.exists():
        _, old = read_csv(p)
        if not (overwrite_same and [[r.get(c, "") for c in cols] for r in old] == [list(r) for r in rows]):
            raise Stop(f"既に存在し、内容が違うため書きません: {p}")
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f, lineterminator="\r\n").writerows(text_rows)


def mid_norm(x: str) -> str:
    x = (x or "").strip()
    return x if (not x or x.startswith("MUNI_")) else "MUNI_" + x


def gate_blocked(gate_rows, mid: str) -> bool:
    for r in gate_rows:
        if mid_norm(r.get("municipality_id", "")) == mid:
            return r.get("report_generation_allowed", "").strip().upper() != "TRUE"
    raise Stop(f"Gate 表に自治体がありません: {mid}")


def make_refs(muni_ids, date: str, gate_rows, used_refs=(), round_q: str = "第1回3Q"):
    """承認番号の行を作る（純粋な関数）。確認①=基本、Gate 解除 -2、切替 -3（Gate 解除なしは切替 -2）。"""
    if not re.fullmatch(r"\d{8}", date):
        raise Stop(f"--date は YYYYMMDD: {date}")
    rows = []
    for m in muni_ids:
        mid = mid_norm(m)
        code = mid[5:]
        base = f"2026{round_q}-{code}-{date}"
        gate = gate_blocked(gate_rows, mid)
        ref_gate = f"{base}-2" if gate else ""
        ref_switch = f"{base}-3" if gate else f"{base}-2"
        for ref in (base, ref_gate, ref_switch):
            if ref and not REF_RE.match(ref):
                raise Stop(f"承認番号の形式が不正: {ref}")
            if ref and ref in set(used_refs):
                raise Stop(f"承認台帳に同じ番号が既にあります: {ref}（日付を変えるか枝番を相談）")
        rows.append([mid, base, ref_gate, ref_switch])
    return rows


def check_ledger(rows, cols):
    """台帳の点検。戻り値: 問題の一覧（空なら合格）。"""
    problems = []
    miss = [c for c in LEDGER_COLS if c not in cols]
    if miss:
        problems.append(f"台帳に必須列がありません: {miss}")
        return problems
    for i, r in enumerate(rows, 2):
        if r["judgment"] not in VALID_JUDGMENTS:
            problems.append(f"{i} 行目 [{r['candidate_name']}]: 判定が不正「{r['judgment']}」（使える語: " + "／".join(sorted(VALID_JUDGMENTS)) + "。別名などは理由欄に書く）")
        if r["judgment"] == "要確認":
            problems.append(f"{i} 行目 [{r['candidate_name']}]: 要確認が残っています（stage は止まります）")
        if not r["audit_ref"].strip():
            problems.append(f"{i} 行目 [{r['candidate_name']}]: audit_ref が空")
        if any(ch in (r.get("reason", "") + r.get("address_original", "")) for ch in ("|",)):
            problems.append(f"{i} 行目 [{r['candidate_name']}]: '|' が含まれています（区切りが壊れます）")
    keys = [(r["municipality_id"], r["candidate_name"]) for r in rows]
    dup = sorted({k[1] for k in keys if keys.count(k) > 1})
    if dup:
        problems.append(f"候補名が重複: {dup}")
    return problems


def check_refs(refs_rows, gate_rows, need_gate_ids):
    problems = []
    by = {mid_norm(r["municipality_id"]): r for r in refs_rows}
    for mid in need_gate_ids:
        r = by.get(mid)
        if not r:
            problems.append(f"{mid}: 承認番号.csv に行がありません"); continue
        for c in ("ref1", "ref_switch") + (("ref_gate",) if gate_blocked(gate_rows, mid) else ()):
            if not REF_RE.match(r.get(c, "") or ""):
                problems.append(f"{mid}: {c} が空、または形式が違います: {r.get(c)!r}")
    return problems


def copy_new(src: Path, dst: Path):
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        return False
    shutil.copy2(src, dst); return True


def run_dir(root: Path, run_id: str) -> Path:
    return root / "データ/private/05-測定データ/04-観光資源確認/一括" / run_id


def load_state(root, run_id):
    p = run_dir(root, run_id) / "state.json"
    if not p.exists():
        raise Stop(f"実行 ID が見つかりません: {run_id}")
    return json.loads(p.read_text(encoding="utf-8"))


FORMAL_REL = "データ/private/05-測定データ/AIV_FORMAL_ROOT_20261114/AI Visibility"


def current_inputs(root: Path, formal_root=None):
    """現行ポインタから、いま現行の入力ファイルと版を解決する（run 作成時の state.json は使わない。層 D(2)）。"""
    fr = Path(formal_root) if formal_root else root / FORMAL_REL
    p = Path(__file__).resolve().parent / "aiv_extract_candidates_one_v3.py"
    spec = importlib.util.spec_from_file_location("aiv_extract_v3", p)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    try:
        return m.resolve(fr)
    except SystemExit as e:
        raise Stop(f"現行ポインタを解決できません: {e}")


def inputs_dir(root: Path, ver) -> Path:
    f = lambda x: str(x).replace(".", "_")
    return root / "データ/private/05-測定データ/04-観光資源確認" / f"入力_現行{f(ver.get('selector', ''))}_Gate{f(ver.get('gate', ''))}"


def do_inputs(root: Path, run_id: str, formal_root=None):
    """現行の入力ファイル（深い正式ルート内）を、既存の形式の浅いフォルダに写す。既にあるファイルは触らない。
    版は現行ポインタから解決する（run 作成時の版ではない）。"""
    st = load_state(root, run_id)
    files, ver = current_inputs(root, formal_root)
    old = st.get("versions", {})
    if old.get("selector") and str(old.get("selector")) != str(ver.get("selector")):
        print(f"注意: この run の作成時の selector は {old.get('selector')}、現行は {ver.get('selector')} です。現行の版のコピーを作ります。")
    d = inputs_dir(root, ver); n = 0
    for k in CURRENT_KEYS:
        p = files.get(k)
        if p and Path(p).exists():
            n += copy_new(Path(p), d / Path(p).name)
    return d, n


def cmd_start(root, a):
    pipe = Path(__file__).resolve().parent / "aiv_free_report_pipeline.py"
    cmd = [sys.executable, str(pipe), "prepare", "--run-name", a.run_name]
    for m in a.muni:
        cmd += ["--muni", m]
    if a.formal_root:
        cmd = [sys.executable, str(pipe), "--formal-root", a.formal_root] + cmd[2:]
    p = subprocess.run(cmd, cwd=str(root), capture_output=True, env=dict(__import__("os").environ, PYTHONIOENCODING="utf-8"))
    out = p.stdout.decode("utf-8", "replace") + p.stderr.decode("utf-8", "replace")
    print(out.strip())
    if p.returncode != 0:
        raise Stop("prepare が失敗しました（上の表示を Claude に貼ってください）")
    run_id = f"{datetime.datetime.now(JST):%Y%m%d}_{a.run_name}"
    d, n = do_inputs(root, run_id, a.formal_root)
    print(f"\n現行の入力ファイルのコピー: {d}（新規 {n} ファイル）")
    print(f"抽出結果は {root / 'データ/private/05-測定データ/04-観光資源確認/出力'} の 候補抽出_… にあります（Claude はそのまま読めます）。")
    print(f"次: Claude に「{run_id} の抽出を読んで台帳を作って」と伝える。")
    print("手順（D-099）: 台帳案ができたら、stage の前に、選んだ 3 資源とそれ以外の候補の両方を独立監査（実在・所在・番地・根拠）で事前確認し、結果を台帳に反映する。")


def cmd_refs(root, a):
    st = load_state(root, a.run)
    gate_cols, gate = read_csv(Path(st["files"]["gate"]))
    used = set()
    ledger = root / "データ/private/05-測定データ/04-観光資源確認/承認台帳_20261114.csv"
    if ledger.exists():
        used = {r["approval_ref"] for r in read_csv(ledger)[1]}
    rows = make_refs(a.muni_id, a.date, gate, used, getattr(a, "round_q", None) or "第1回3Q")
    spec = root / "データ/private/05-測定データ/04-観光資源確認/追記指定" / f"承認番号_{st['run_name']}.csv"
    write_csv_new(spec, REFS_COLS, rows, overwrite_same=True)
    dst = run_dir(root, a.run) / "承認番号.csv"
    if dst.exists() and [[r.get(c, "") for c in REFS_COLS] for r in read_csv(dst)[1]] != rows:
        n = 1
        while dst.with_name(f"承認番号.旧{n}.csv").exists():
            n += 1
        dst.rename(dst.with_name(f"承認番号.旧{n}.csv"))   # 削除せず退避
    write_csv_new(dst, REFS_COLS, rows, overwrite_same=True)
    print("承認番号を書きました（追記指定と run フォルダの両方）:")
    for r in rows:
        print("  ", ",".join(r))


def cmd_check(root, a):
    st = load_state(root, a.run)
    cols, rows = read_csv(Path(a.ledger))
    problems = check_ledger(rows, cols)
    gate_cols, gate = read_csv(Path(st["files"]["gate"]))
    ids = [mid_norm(r["municipality_id"]) for r in rows]
    ids = sorted(set(ids))
    spec = root / "データ/private/05-測定データ/04-観光資源確認/追記指定" / f"承認番号_{st['run_name']}.csv"
    dst = run_dir(root, a.run) / "承認番号.csv"
    for p in (spec, dst):
        if not p.exists():
            problems.append(f"承認番号ファイルがありません: {p}")
    if spec.exists() and dst.exists():
        if read_csv(spec)[1] != read_csv(dst)[1]:
            problems.append("追記指定側と run フォルダ側の承認番号.csv が一致しません（run フォルダ側を差し替える）")
        problems += check_refs(read_csv(dst)[1], gate, ids)
    if problems:
        print("NG:")
        for x in problems:
            print("  -", x)
        raise Stop(f"点検で {len(problems)} 件の問題")
    print("OK: 台帳の判定語・承認番号・run フォルダとの一致を確認しました。stage に進めます。")


def cmd_inputs(root, a):
    d, n = do_inputs(root, a.run, a.formal_root)
    print(f"現行の入力ファイルのコピー: {d}（新規 {n} ファイル）")


def cmd_ready(root, a):
    """refs → check → stage を 1 回で実行する（準備の一括化）。approve1/approve2 は含まない。"""
    st = load_state(root, a.run)
    if st.get("phase") not in ("prepare_done", "stage_failed"):
        print(f"完了済みです（現在の段階: {st.get('phase')}）。何も実行しませんでした。")
        return
    default = root / "データ/private/05-測定データ/04-観光資源確認/追記指定" / f"{st['run_name']}_レビュー台帳.csv"
    ledger = a.ledger or str(default)
    if not Path(ledger).exists():
        raise Stop(f"台帳が見つかりません: {ledger}（--ledger で指定する）")
    a.ledger = ledger
    print("== 1/3 refs ==")
    cmd_refs(root, a)
    print("\n== 2/3 check ==")
    cmd_check(root, a)
    print("\n== 3/3 stage ==")
    pipe = Path(__file__).resolve().parent / "aiv_free_report_pipeline.py"
    cmd = [sys.executable, str(pipe)]
    if a.formal_root:
        cmd += ["--formal-root", a.formal_root]
    cmd += ["--repo-root", str(root), "stage", "--run", a.run, "--ledger", ledger]
    for k in ("candidates", "append_spec", "reorder_spec", "measured"):
        v = getattr(a, k, None)
        if v:
            cmd += ["--" + k.replace("_", "-"), v]
    p = subprocess.run(cmd, cwd=str(root), capture_output=True, env=dict(__import__("os").environ, PYTHONIOENCODING="utf-8"))
    print((p.stdout.decode("utf-8", "replace") + p.stderr.decode("utf-8", "replace")).strip())
    if p.returncode != 0:
        raise Stop("stage が止まりました（上の表示を Claude に貼ってください）。refs・check までは完了しています")


def main(argv=None):
    ap = argparse.ArgumentParser(description="無償レポート作成の起動・点検")
    ap.add_argument("--repo-root"); ap.add_argument("--formal-root")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("start"); p.add_argument("--run-name", required=True); p.add_argument("--muni", action="append", required=True)
    p = sub.add_parser("refs"); p.add_argument("--run", required=True); p.add_argument("--muni-id", action="append", required=True); p.add_argument("--date", required=True); p.add_argument("--round-q", help="承認番号の回と四半期。例: 第2回4Q（省略は第1回3Q）")
    p = sub.add_parser("check"); p.add_argument("--run", required=True); p.add_argument("--ledger", required=True)
    sub.add_parser("inputs").add_argument("--run", required=True)
    p = sub.add_parser("ready"); p.add_argument("--run", required=True); p.add_argument("--muni-id", action="append", required=True); p.add_argument("--date", required=True); p.add_argument("--round-q", help="承認番号の回と四半期。例: 第2回4Q（省略は第1回3Q）")
    p.add_argument("--ledger")
    for k in ("candidates", "append-spec", "reorder-spec", "measured"):
        p.add_argument("--" + k)
    a = ap.parse_args(argv)
    for s in (sys.stdout, sys.stderr):
        try: s.reconfigure(encoding="utf-8")
        except Exception: pass
    root = root_of(a)
    try:
        {"start": cmd_start, "refs": cmd_refs, "check": cmd_check, "inputs": cmd_inputs, "ready": cmd_ready}[a.cmd](root, a)
    except Stop as e:
        print("STOP:", e, file=sys.stderr); return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
