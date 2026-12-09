# scripts/

補助スクリプト。

- `validate_roles.py`: 役割台帳の整合検証（AI_ROLES.csv・role.yaml・org.yaml・services・approval-rules の照合）。`python scripts/validate_roles.py`。食い違いがあれば列挙して終了コード 1。`--export roles.json` で検証後に役割一覧を書き出す（将来の DB 取込用）。

## R1（地域ビジビリティ）の値取り出し
- `aiv_r1_values.py`: 正式データ（pointer と SHA 固定・読み取り専用）から 1 自治体分の値ファイル（values.json・slot_status.csv・evidence・manifest.json）を作る。`py scripts\aiv_r1_values.py --ids 304018`。ゲートが 1 つでも失敗したら値ファイルを作らずに止まる。設計: `文書/設計/R1_T1_値取り出し_実装設計.md`。
- `aiv_r1_values_accept38.py`: 無償レポート作成済み 38 自治体の値と突き合わせる受入確認（読み取り専用）。2026-11-17 の実行は 950 項目すべて一致。
- `aiv_r1_cell_size_probe.py`・`aiv_r1_t1_probe.py`・`aiv_r1_p7_exception_probe.py`: 設計時の事前確認（セル数・再現・例外 4 行の原因）。読み取りのみ。
- `aiv_r1_render.py`: R1 詳細版レポートの下書き PDF を描く（T6・作成中）。values.json だけを入力に、HTML → Chrome headless → PDF。表紙と 16〜33 頁に対応。`--provisional` で ChatGPT の値を AI3種平均の代わりに表示（内部確認用。赤字注記付き）。Python の `fonttools` が必要（`py -m pip install fonttools`）。出力先は空のフォルダにする。納品物ではない。
- `aiv_r1_run_probe.py`: API の応答記録（Batch の output.jsonl など）から、モデル名と作成日時を全件集計する（読み取り専用。API 送信・書き込みなし）。`py scripts\aiv_r1_run_probe.py --root "<production_runs のフォルダ>"`。
- 試験は `tests/unit/test_r1_values.py`。PC で pytest が一時フォルダの権限で失敗するときは、`$env:TEMP = "C:\Users\user\pytest-tmp"; $env:TMP = $env:TEMP` を先に実行する。

## 第 2 回 出現率測定（ChatGPT）の質問一覧（2026-12-01 追加、判断ログ D-112・D-113）
- `aiv_r2_build_question_list.py`: 第 1 回の質問一覧（`ai_execution_list_v3.csv`。読み取りのみ）から、第 2 回の質問一覧（全件 14,592 問）と試行用の一覧（672 問）を作る。**API は呼ばない**。第 1 回の条件と並び順を維持し、質問文は D-096・D-100・D-109〜D-111 に従う（地方ブロックは県名の一覧入りで、九州・東北のみ注記）。各質問に範囲外判定用の `expected_prefectures` 列を持たせる。`py -X utf8 scripts\aiv_r2_build_question_list.py --source "<ai_execution_list_v3.csv>" --out-full "<全件の出力先.csv>" --out-trial "<試行の出力先.csv>"`（`--seed` の既定は 20261201）。同じ入力・同じシードなら出力は同一（2026-12-01 の出力 SHA-256: 全件 838be720…fb9f6、試行 3e4f7a0b…126d5）。出力先は `データ/private/05-測定データ/01-出現率/2026年第2回/01_質問一覧/`。試験は未作成（2026-12-01 の作成時に、件数・ID・条件の組み合わせ・質問文の語・注記の検査を実行）。回答形式の文の文言は暫定。**質問文 v3（2026-12-03・判断ログ D-147。PROMPT_VERSION は `AIV_APPEARANCE_CHATGPT_R2_MUNICIPALITY_TOP10_V3_2026-12-03_DRAFT`）**: v2 に、対象地域の外の自治体を挙げさせない文（都道府県: 「○○に含まれない自治体は、1つも挙げないでください。書く前に、各自治体の所属都道府県が○○であるか確認してください。」、地方ブロック: 県名の一覧に含まれるか確認、全国: なし）と、全層共通の「注記・訂正・補足の文は書かず、順位の行だけを出力してください。」を追加した。入れ直し・繰り上げの指示は入れない（順位の歪みを避けるため）。第 2 回の本番（全 14,592 問・引き直し 21 回）はこの v3 で行った（判断ログ D-148〜D-179）。
- `aiv_r2_make_batch_input.py`: 第 2 回の質問一覧 CSV から、OpenAI Batch の入力 JSONL（1 モデル 1 ファイル）と manifest（条件・件数・SHA・費用の見積もり）を作る。**API は呼ばず、API キーも扱わない**。`reasoning.effort` は必須で none／low のみ（省略すると GPT-6 系は既定の medium になるため。判断ログ D-116）。既存ファイルは上書きしない。`py -X utf8 scripts\aiv_r2_make_batch_input.py --questions "<質問一覧.csv>" --model gpt-6-luna --effort none --out-jsonl "<出力.jsonl>" --out-manifest "<出力.manifest.json>"`（`--dry-run` で検査と見積もりのみ）。`max_output_tokens` の既定 4,000 は暫定。試験は未作成。
- `aiv_r2_parse_results.py`: 第 2 回の Batch 結果（output JSONL。読み取りのみ）を読み、回答の形式（「N位｜自治体｜スポット｜理由」）を検査して、回答ごとの表・順位の行ごとの表・集計（JSON）を出す。検出して記録するだけで止めない（D-107）: 4 区切りでない・順位が 1〜10 以外・順位の重複・同じ自治体表記の重複・理由が空・200 字超・途中で切れた（truncated）・status が completed でない・API エラー・形式が読めない。結果の usage から実トークン数と実費の目安も出す。**API は呼ばない。自治体マスターとの照合（範囲外の停止を含む）は別工程で未作成**で、自治体名は原文のまま出力する。`py -X utf8 scripts\aiv_r2_parse_results.py --results "<output.jsonl>" --questions "<質問一覧.csv>" --out-dir "<出力先>" --tag <識別子>`。試験は `tests/unit/test_r2_appearance.py`（合成データ。Batch 入力作成の試験も含む）。GPT-6 系の結果本文の細部は実物で未確認。
- `aiv_r2_run_realtime.py`: Batch 入力 JSONL を、リアルタイムの Responses API で 1 件ずつ実行し、Batch の output と同じ形の JSONL に書く（`--yes` がないと API を呼ばない確認のみ。キーは環境変数 OPENAI_API_KEY。課金上限・認証エラーで全体停止。429/5xx は再試行。既存の出力は上書きしない。`--resume` で再開）。**費用が出る。社長の承認後に人間が実行する。Claude は実行しない**。標準料金は Batch の 2 倍。`py -X utf8 scripts\aiv_r2_run_realtime.py --input "<入力.jsonl>" --output "<出力.jsonl>" --limit 8 --yes`。試験は `tests/unit/test_r2_run_realtime.py`（模擬サーバーのみ。実 API・キーは使わない）。
- `aiv_r2_match_municipalities.py`: `aiv_r2_parse_results.py` の行表の自治体名を、Mart v2.4 の自治体マスター（SQLite。`mode=ro`）に照合し、質問の地域の範囲外を検出して**終了コード 2 で停止**する（D-105・D-108）。**同名の自治体は、県名の根拠（自治体欄の県名）または全国で一意のときだけ割り当て**、それ以外は ambiguous_name として候補つきで別枠に記録する（誤った都道府県への分類を避けるため。D-119）。例外: **都道府県の質問**で、県名のない同名自治体のうち質問の県の候補が 1 つだけなら割り当てる（flags に assigned_by_question_prefecture。D-141）。政令市の区・「東京 23 区」・都道府県名・参考のみの村・未一致も別枠に記録。**API は呼ばない**。`py -X utf8 scripts\aiv_r2_match_municipalities.py --rows "<r2_rows_*.csv>" --questions "<質問一覧.csv>" --master "<Mart v2.4 の .sqlite>" --out-dir "<出力先>" --tag <識別子>`。試験は `tests/unit/test_r2_match.py`（合成マスター）。別名・旧名の表は無い。
- `aiv_r2_preserve_raw.py`: 第 2 回の回答原文（Batch の入力・manifest・結果・エラー・状態 JSON）の保全の記録と検証。`record` は各ファイルの SHA-256・サイズ・行数、入力と結果の突き合わせ（欠け・重複・想定外の custom_id）、manifest と入力 SHA の一致、取得期限の目安（公式の既定は作成から 30 日）を記録（既存の記録は上書きしない）。`verify` は記録といまのファイルを照合し、違えば終了コード 1。**API は呼ばず、対象ファイルは読み取りのみ**。`py -X utf8 scripts\aiv_r2_preserve_raw.py record --tag <識別子> --input … --output … [--manifest … --error … --batch …] --out-dir …` ／ `… verify --record … --dir …`。試験は `tests/unit/test_r2_preserve.py`。手順は `データ\private\05-測定データ\01-出現率\2026年第2回\05_保全\手順.txt`。
- `aiv_r2_judge_quality.py`（2026-12-09 追加。判断ログ D-164・D-184〜D-196）: 聞き直しの回答の品質判定。従来基準（形式不備・理由の空欄・順位の重複・同じ自治体の重複・順位の欠け・状態・範囲外・照合不能）と、内容の基準（10 件未満・注記・訂正・他自治体のスポットの明記・施設型スポットの重複。広域スポットの重複は可）。`--rows`・`--responses`・`--match` を読み、`bad_<tag>.txt` を作る。API は呼ばない。既存のファイルは上書きしない。試験 `tests/unit/test_r2_select.py`。
- `aiv_r2_select_final.py`（2026-12-09 追加。D-188・D-220）: 最終データの選択。聞き直しの 1 回分を、直前の最終データ（選択表・照合表）に取り込む。従来基準・内容の基準（10 件未満を除く）に合格し、件数が減らない（`--require-increase` では増える）質問だけ新しい回答に切り替え、新しい選択表・照合表・未改善の一覧を作る。元の回答原文は変更しない。API は呼ばない。例外 D-219 の 3 問は手作業で、このスクリプトでは扱わない。判定は retry84 の記録（不合格 2 問・採用 3 問・10 件未満 61 問）と一致することを確認した。
- `aiv_r2_appearance_rate.py`（2026-12-09 追加。D-279・D-280）: 出現率の計算。最終データの照合表・質問一覧・自治体マスター（Mart v2.4。読み取りのみ）から、`--k` 位以内の出現数と率（全体・全国・地方ブロック・都道府県×ジャンル）と、同行者・季節・旅程別の率を CSV と summary に出す。質問×自治体は 1 回、重みなし。採用値は K=7（第 1 回の K=3 とは比較できない）。K=3・7・10 のすべてで、既存の CSV とバイト単位で一致することを確認した。試験 `tests/unit/test_r2_rate.py`。API は呼ばない。
- `aiv_r2_build_mart.py`（2026-12-09 追加。D-281）: 第 2 回 Mart（SQLite。版 r2_1.0）の作成。Mart v2.4 の自治体マスター等を複製し、同じ表の構成に順位 1〜10 の全回答表 `r2_answer_row` を加え、検証（件数・合計の一致・外部キー・integrity_check）を記録する。原本は変更せず、出力先が既にあるときは作らない。API は呼ばない。既存の第 2 回 Mart と、作成日時の列を除いて同じ内容になることを確認した。専用の試験は無い（既存の Mart との一致で確認）。
- `aiv_r2_content_scan.py`（2026-12-09 追加。D-276・D-277）: 最終データの理由欄の「条件への不一致の自己申告」（「ありません」「確認できない」「限られ」「ものの」「少ない」「ない」などを含む文。「無理のない」など不一致でない言い回しは除く）を検査し、質問ごとに A〜F に分類する（A〜C は山岳・スキー・スノーボードでスキー施設なしの記述のみ。春・夏秋・冬。D は 6 割以上の順位、E は 2 順位以上 6 割未満、F は 1 順位）。除外の基準ではなく、報告書の留意点。第 2 回 Mart の `r2_answer_row` と質問一覧 CSV を読み取りのみで開き、出力先が既にあるときは作らない。API は呼ばない。**当時（D-276）の検査コードはファイルに残っておらず、記述から書き直したもの**で、同じ結果にはならない（当時 640 問・今回 650 問。分類が同じ問 608／633、順位単位で一致 678・過検出 20・見落とし 38）。`--compare` で当時の一覧との差を表示できる。試験は `tests/unit/test_r2_content_scan.py`。
- 聞き直し 1 回ごとの実行用の補助スクリプト（解析→照合→判定→採用→保全→次の入力の作成と、判断ログの文面の生成を続けて行うもの）は、パスが作業環境に固定のためリポジトリに入れていない。手順と規則は `文書/手順書/第2回出現率_聞き直し手順.md` に書いた（上の各スクリプトを順に実行する）。

## 無償レポート作成（STEP4）の主なスクリプト
- `aiv_make_free_report.py`: 無償診断レポート（FMT v2.24 の pptx）を作る。`--formal-root` と `--ids` のみの正式版は `データ/private/06-STEP4作業/出力/無償レポート/<測定期>/PowerPoint/{自治体}_無償診断レポート.pptx` へ（既定の測定期は `2026年9月測定`、`--measurement` で変更。同名があると、確認なしで同じ測定期の `旧版/PowerPoint`・`旧版/PDF` へ「…_更新前_日時」の名前で移してから作り直す。旧版は上書きしない。`--overwrite` は旧版を残さず上書きする）。試作・一括・検証は `旧版・試作/` へ。測定日の欄が長い日付でも枠に収まるよう、境界の図形を右へ動かす処理（`widen_cond_date`）を含む。
- `aiv_resource_reorder_v1.py`: 1 自治体専用の観光資源の並べ替え・改名・別名の追加（op=SLOT／RENAME／ALIAS／NEWASSET／ADDRNOTE／RELFIX／CLEAR）を stage に作る。RELFIX は関係を SELF_RESOURCE に訂正（REGIONAL_CONTEXT に加え、2026-11-27 から BROAD_AREA も対象。山・川・渓谷の D-090）、CLEAR は枠を空にする（2026-11-20 追加。埋まっている枠は全て指定、空の枠は省略可）。試験は tests/unit/test_resource_reorder.py。承認番号・audit_ref が空なら停止。基準データは読み取りのみで、前後の SHA を照合する。拡張版（CLEAR・RELFIX）の独立レビューは未実施。
- `aiv_free_report_pipeline.py`（2026-11-20 追加）: 追記型の自治体について、候補抽出から切替・レポート生成までを段階ごとにまとめて実行する（既存ツールを順に呼ぶだけで、変更しない）。`prepare --run-name 名前 --muni 自治体名:都道府県`（候補抽出）→ 台帳・追記指定・測定固有名詞を `追記指定/{名前}_レビュー台帳.csv` などに用意 → `stage --run 実行ID`（baseline・台帳チェック・追記 stage を 2 回・差分要約）→ `approve1 --run 実行ID`（Gate 解除・リリース構築・検証・予行）→ `approve2 --run 実行ID`（切替・レポート生成・自動検査）。承認番号は実行ID フォルダの `承認番号.csv`（municipality_id, ref1, ref_gate, ref_switch）に、社長が指定した値を書く（スクリプトは採番しない）。要約は `データ/private/06-STEP4作業/資源確認/一括/{実行ID}/要約_{段階}.md`（2026-11-30 に一時保存から変更。D-106）。本番を変えるのは approve2 の切替だけ。停止条件・設計は `文書/設計/無償レポート一括作成スクリプト設計案.md`。入れ替え・関係の訂正・枠を空にする自治体は、第 2 版（2026-11-20）で対応。追記指定の代わりに `追記指定/{名前}_並べ替え指定.csv`（または `stage --reorder-spec`）を置く（1 回の実行に追記か入れ替えのどちらか一方、入れ替えは 1 自治体）。試験は `tests/unit/test_free_report_pipeline.py`（既存ツールをスタブに差し替え。実データでの通し試験は未実施）。
- `aiv_free_report_start.py`（2026-11-30 追加、判断ログ D-097）: 自治体ごとに繰り返す準備と点検を 1 コマンドにする補助（既存ツールは変更しない）。`start --run-name 名前 --muni 自治体名:都道府県`（正式ルートの解決・候補抽出 → 現行の入力ファイルを浅いフォルダ `資源確認/入力_現行{selector版}_Gate{Gate版}/` にコピー。一時保存は使わない）、`refs --run 実行ID --muni-id MUNI_xxxxxx --date YYYYMMDD`（承認番号.csv を作る。確認①=基本・Gate 解除=-2・切替=-3、Gate 解除なしは切替=-2。追記指定と run フォルダの両方に同じ内容で書き、承認台帳に同じ番号があれば止まる）、`check --run 実行ID --ledger 台帳.csv`（stage の前の点検。判定語は aiv_gate_ledger_check.py の正本と同じ、必須列、承認番号の形式と Gate 解除の列、追記指定と run フォルダの承認番号の一致）、`inputs --run 実行ID`（現行の入力ファイルのコピーだけをやり直す）。標準の順序（D-099）: start → 台帳案 → **観光資源の事前確認（選んだ 3 資源と、それ以外の候補の両方を独立監査）** → 台帳へ反映 → refs → check → stage → approve1 → approve2。試験は `tests/unit/test_free_report_start.py`（9 件。独立レビューは未実施）。
- 追記 → Gate → リリース → 切替の流れ: `aiv_resource_append_v2.py` → `aiv_gate_ledger_check.py` → `aiv_gate_release_stage.py` → `aiv_release_build.py` → `aiv_release_switch_v2.py`（validate／switch／rollback）。`aiv_gate_version_stage.py` は旧版（版名を直書き）で、現在は使わない。

## 正式データの軽量版・現行版の索引（2026-11-30 追加）
- `aiv_apa_mart_lite.py`: 正式 APA Report Mart（約 1.8 GB）から、自治体分析メモで使うテーブル（municipality_master・rankings・formal_source_registry・municipality_comparisons）だけを写した軽量版を作る。正式 Mart は `mode=ro&immutable=1` で開き、処理の前後でサイズ・更新時刻が同じことを確認する。値は再計算・加工せず、列ごとの型の内訳（NULL と 0 の区別）・長さ・数値合計を正式 Mart と突き合わせ、違えば採用しない。元の SHA-256・サイズ・抽出日を軽量版の中（`_lite_provenance`）と隣の `.manifest.json` に残す。`py -X utf8 scripts\aiv_apa_mart_lite.py --inspect`（中身の確認のみ）→ `--build`（既定の出力先は `04-自社資料/営業資料/自治体分析メモ_FMT/軽量版`。正式ルートの中なら停止）。400MB 以上なら終了コード 2。正式 Mart が更新されたら作り直す。試験は合成データで実施（実データでの実行は未実施）。
- `aiv_formal_index.py`: 現行ポインタ（`*_formal_current.json` など）を読み、現行の版と置き場所の索引（`現行版索引.md`）と、outputs の版フォルダ・バックアップの整理案（`旧版整理案.csv`）を作る。読み取りのみで、移動・削除はしない。ポインタに無い値は「未取得」と書き、推測しない。`py -X utf8 scripts\aiv_formal_index.py`（既定の出力先は `05-測定データ/現行版索引`）。
- `aiv_assert_current.py`（2026-12-01 追加、判断ログ D-123）: 共通資産台帳（master・alias・relation・selector スロット・Gate 判定表）のファイルまたはフォルダが、現行ポインタの SHA と一致するかを検査する（読み取りのみ）。古ければ終了コード 1 で停止。`py -X utf8 scripts\aiv_assert_current.py --formal-root "<…\AI Visibility>" <フォルダ|ファイル>`。試験は `tests/unit/test_assert_current.py`（6 件）。`aiv_make_free_report.py` は `--formal-root` が無いと停止する（旧い `資源確認/入力` を読まないため。`--verify38` を除く）。

## 更新履歴（新しい順）

| 日付 | 変更 |
|---|---|
| 2026-12-09 | aiv_r2_content_scan.py（D-276 の理由欄の検査。書き直し）を追加。聞き直し 1 回ごとの補助スクリプトを入れていない旨を、手順書への参照に更新 |
| 2026-12-09 | aiv_r2_judge_quality.py・aiv_r2_select_final.py・aiv_r2_appearance_rate.py・aiv_r2_build_mart.py を追加（第 2 回の最終データの判定・選択、出現率の計算、Mart の作成。作業環境のスクリプトをパスを引数にして整理。判断ログ D-180〜D-283）。試験 test_r2_select.py・test_r2_rate.py を追加。第 2 回の節にリポジトリ外のスクリプトの注記を追加 |
| 2026-12-05 | aiv_r2_build_question_list.py の説明を更新（質問文 v3: 範囲外を挙げさせない文と、注記を書かせない文。判断ログ D-147。コードの変更は 2026-12-03〜04 に実施済みで、この日は説明のみ）。引き直しの入力は、aiv_r2_make_batch_input.py（--effort none）で作り、最後の 17 問の effort low の入力（retry21）だけは retry20 の入力 JSONL の reasoning.effort を none→low に書き換えて作った（その他は同一。manifest に記載。判断ログ D-177）。 |
| 2026-12-03 | aiv_r2_run_realtime.py を修正（API キーがエラー記録に出る不具合を直した: エラー文のキーを伏せる。キーの前後の空白・改行を除き、日本語・空白・改行が残るキーは実行前に止める。試験 6 件。判断ログ D-144）。 |
| 2026-12-03 | aiv_r2_run_realtime.py を追加（リアルタイム API での実行。判断ログ D-142。試験 test_r2_run_realtime.py 4 件）。aiv_r2_build_question_list.py を更新（質問文 v2: 自治体名に都道府県名を付けさせる。PROMPT_VERSION を V2 に）。 |
| 2026-12-03 | aiv_r2_match_municipalities.py を更新（都道府県の質問で、県名のない同名自治体を、質問の県の候補が 1 つだけなら割り当てる。flags=assigned_by_question_prefecture。判断ログ D-141。試験 test_r2_match.py も更新）。 |
| 2026-12-01 | aiv_make_free_report.py: 同名の正式版があるとき、停止せず旧版フォルダへ自動で退避してから作り直すようにした（社長の指示。試験は tests/unit/test_make_free_report_archive.py） |
| 2026-12-01 | aiv_assert_current.py を追加（古い共通資産台帳の誤用防止。D-123）。aiv_make_free_report.py は --formal-root が無いと停止するようにした |
| 2026-12-01 | aiv_r2_preserve_raw.py（第 2 回出現率の回答原文の保全の記録と検証。API は呼ばない。判断ログ D-120）と試験 tests/unit/test_r2_preserve.py を追加 |
| 2026-12-01 | aiv_r2_match_municipalities.py（第 2 回出現率の自治体照合と範囲外の停止。API は呼ばない。判断ログ D-119）と試験 tests/unit/test_r2_match.py を追加 |
| 2026-12-01 | aiv_r2_parse_results.py（第 2 回出現率の Batch 結果の形式検査。API は呼ばない。判断ログ D-117）と試験 tests/unit/test_r2_appearance.py（Batch 入力作成の試験を含む）を追加 |
| 2026-12-01 | aiv_r2_make_batch_input.py（第 2 回出現率の Batch 入力 JSONL の作成。API は呼ばない。判断ログ D-116）を追加。試験は test_r2_appearance.py に追加 |
| 2026-12-01 | 第 2 回質問一覧の出力先フォルダ名を `2026年第2回` に直した（判断ログ D-115）。コードは変更なし |
| 2026-12-01 | aiv_r2_build_question_list.py（第 2 回出現率の質問一覧の作成。API は呼ばない）を追加。試験は未作成 |
| 2026-11-30 | aiv_apa_mart_lite.py（APA Mart の軽量版）と aiv_formal_index.py（現行版の索引・旧版整理案）を追加。合成データでの試験のみ。実データでは未実行 |
| 2026-11-27 | 独立レビューの指摘を aiv_resource_append_v2.py に反映（CSV 読込で "NA" 等を欠損扱いしない／自由記述の `|`・制御文字を不採用／diff に旧 updated_at を記録／docstring に extend の対象・`;` 正規化・BROAD_AREA の扱い（append は訂正しない、reorder の RELFIX は受ける）を明記）。試験 4 件追加（29 件合格） |
| 2026-11-30 | 一時保存を使わない変更（D-106）: aiv_free_report_pipeline.py の要約を実行 ID フォルダへ、検査用コピーを廃止。aiv_free_report_start.py は入力コピーのみ（share→inputs）。試験 20 件・9 件 |
| 2026-11-30 | 標準の順序に「観光資源の事前確認」を追加（D-099。start の案内表示も更新） |
| 2026-11-30 | aiv_free_report_start.py を追加（沼津市で起きた誤りの再発防止。D-097）。試験 9 件 |
| 2026-11-27 | aiv_resource_reorder_v1.py の RELFIX を BROAD_AREA にも対応（D-090）。試験 2 件追加（21 件合格）。京都府南部 5 自治体の切替を一括作成スクリプトで実施（D-091） |
| 2026-11-20 | aiv_free_report_pipeline.py 第 2 版: 入れ替え指定（aiv_resource_reorder_v1.py）に対応 |
| 2026-11-20 | aiv_resource_reorder_v1.py に CLEAR・RELFIX を追加し、NA の保持・`|` 拒否・版/時刻の検査などを修正。tests/unit/test_resource_reorder.py を追加 |
| 2026-11-20 | aiv_free_report_pipeline.py を追加（追記型の自治体の一括作成。第 1 版） |
| 2026-11-19 | aiv_make_free_report.py の出力先を測定期別の構成に変更し、測定日の枠を修正。aiv_resource_reorder_v1.py を追加（福岡市の入れ替え用）。STEP4 の主なスクリプトの説明を追加 |
| 2026-11-20 | aiv_r1_render.py（R1 下書き PDF のレンダラ。表紙・16〜33 頁）を追加 |
| 2026-11-19 | aiv_r1_run_probe.py（測定日・モデルの確認）を追加 |
| 2026-11-19 | R1 の値取り出し・受入確認・事前確認のスクリプトの説明を追加 |
| 2026-11-04 | validate_roles.py を追加（2-2） |

## save.py（保存の一括実行）
`py scripts\save.py "メッセージ"` … 単体試験 → 役割定義の検証 → 変更一覧 → y/N 確認 → commit → push。
- `--dry-run`（確認だけ）/ `--no-push` / `--yes`（確認を省く）/ `--skip-tests`（試験を省く。記録に残る）
- 止まる条件: 試験失敗、役割定義エラー、秘密らしいファイル（.env・鍵・データ/private・registry.yaml）、main 以外のブランチ。止まれば commit も push もしない。
- push だけ失敗したときは commit は済んでいる。`git push` だけ再実行する。
