# ステータス設計

tasuki の共通ステータスモデル。Redmine・Jira のステータスには手を入れず、tasuki がツールのステータス・担当者・コメント内のコマンドなどの信号から、この共通ステータスを「影のステータス」として組み立てる（仕組みは [architecture.md](architecture.md) の 3 章）。

設計の原則は 3 つ。

1. **待ちと固定枠を独立したステータスにする**。ステータスごとの滞留時間が、そのまま時間の区分ごとの時間になる
2. **ボールを持っている組織を常に 1 つに決める**。担当者とは別に「ボール保持組織」を tasuki が持つ
3. **承認と受け渡しは、記録がそろっているかを判定する**。そろっていなければ知らせ、判断の根拠を後から追えるようにする

## 共通ステータス

| ID | 名前 | 区分 | ボール保持 | flow.yaml の工程 |
|---|---|---|---|---|
| NEW | 起票 | work | 開発管理 | s2 |
| WAIT_ACCEPT | 受付待ち | wait | 開発管理 | s3 |
| TRIAGE | 受付・振り分け | work | 開発管理 | s4 |
| WAIT_ASSIGN | 割当待ち | wait | 協力会社 | s5 |
| INVESTIGATING | 原因調査中 | work | 協力会社 | s6, s9, q1 |
| WAIT_INFO | 情報待ち | wait | 起票者 または 環境管理 | q2 |
| WAIT_ENV | 環境枠待ち | fixed | 環境管理 | s7 |
| REPRODUCING | 再現・ログ取得 | proc | 環境管理 | s8 |
| WAIT_SPEC | 仕様判断・回答待ち | wait | 開発管理 または 顧客 | s10, s11（分岐） |
| PLANNING | 対処方針・影響見積 | work | 協力会社 | s12 |
| WAIT_JUDGE | 方針承認待ち | fixed | PM・会議体 | s13, s14 |
| FIXING | 修正中 | work | 協力会社 | s15 |
| REVIEW | 一次レビュー | work | 協力会社 | s16 |
| APPROVAL | 修正承認 | work | 開発管理 | s17 |
| WAIT_DEPLOY | 反映枠待ち | fixed | 環境管理 | s18 |
| DEPLOYING | 資材反映 | proc | 環境管理 | s19 |
| RETEST | 再テスト | work | 開発管理 | s20 |
| WAIT_RELEASE | リリース待ち | fixed | 開発管理 | s21 |
| RELEASE_APPROVAL | リリース承認待ち | fixed | PM・会議体 → 顧客 | s22, s23 |
| RELEASED | 商用リリース済み | proc | 環境管理 | s24 |
| CLOSED | クローズ | — | — | s25 |
| ON_HOLD | 保留 | — | 開発管理 | リードタイム集計から除外 |
| REJECTED | 却下・対象外 | — | — | 理由区分を必須にする |

「追加情報依頼」（q1）は独立したステータスにせず、INVESTIGATING → WAIT_INFO への遷移として扱う。往復回数は WAIT_INFO に入った回数で数える。

## 遷移のガード（lint）

遷移そのものは止めない。条件を満たさない遷移を検知したら、コメントと Teams で知らせ、期限や回数を超えたらエスカレーションする（architecture.md の 7 章）。

| 遷移 | 条件 | 対応する機能 |
|---|---|---|
| NEW → WAIT_ACCEPT | 故障の種類ごとの必須情報がそろっている | F1 受け取り基準 lint |
| WAIT_ASSIGN → TRIAGE（受け取り拒否） | 拒否理由と、満たしていない必須項目の指定。必須情報がそろっているチケットは拒否できない | F1 |
| INVESTIGATING → WAIT_INFO | 依頼項目（構造化）とボール保持組織。往復が 3 回に達したら PM へエスカレーション | F2, F5 |
| WAIT_JUDGE → FIXING | 判定会議 ID と判定結果（恒久対処・暫定対処・次回送り）。特急ルートは承認者と事後報告フラグ | F5 |
| APPROVAL → WAIT_DEPLOY | 原因分類と混入工程 | F16 原因分類チェック |
| REVIEW / APPROVAL / RETEST → FIXING（差し戻し） | 差し戻し理由 | F5 |
| WAIT_RELEASE → RELEASE_APPROVAL | 対象バージョン（Fix Version） | F18 |
| RELEASE_APPROVAL → RELEASED | リリース判定 ID、同じバージョンの全チケットが再テスト済み | F18 リリース判定 lint |
| * → REJECTED | 理由区分（仕様どおり・重複・再現せず・対象外） | F5 |

## tasuki が持つ項目

ツールのカスタムフィールドは追加せず、次の項目は tasuki のデータベースに持つ。人が入力するものは、コメント内の tasuki コマンド、または tasuki 画面・Teams から受け取る。

| 項目 | 型 | 用途 |
|---|---|---|
| 故障の種類 | 選択 | 受け取り基準 lint の判定キー |
| ボール保持組織 | 選択（開発管理・環境管理・協力会社・顧客・PM） | ボール保持時間の集計 |
| 往復回数 | 数値（自動） | やり取り KPI |
| 依頼項目 | テキスト（構造化） | 情報待ちの中身 |
| 判定会議 ID／リリース判定 ID | テキスト | 承認の根拠 |
| 判定結果 | 選択 | 恒久・暫定・次回送り |
| 原因分類／混入工程 | 選択 | 品質分析 |
| 差し戻し理由 | 選択＋テキスト | AI 品質 KPI |
| AI 利用 | 複数選択（F1〜F19） | AI 効果 KPI の比較 |
