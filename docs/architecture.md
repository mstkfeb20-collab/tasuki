# アーキテクチャ設計（Redmine / Jira）

対象のチケット管理ツールは、まず Redmine と Jira（Cloud と思われる。URL が `*.atlassian.net` なら Cloud）の 2 つ。Jira Data Center も同じアダプタで扱えるようにしておく。

**tasuki はチケット管理ツールに外付けする。** ツールのワークフロー、カスタムフィールド、プラグイン、Automation、Forge は使わない。ツールに求めるのは次の 2 つだけ。

| ツールに求めること | 必須か | 用途 |
|---|---|---|
| API 用アカウント（チケットの読み取りとコメントの書き込み） | 必須 | 履歴の取得、lint 結果や AI の提案をコメントで返す |
| Webhook の登録 | 任意 | 反応を速くする。登録できなければ差分ポーリングだけで動く |

## 1. 目的

| 能力 | 中身 | 関係するドキュメント |
|---|---|---|
| 計測 | 遷移と周辺の信号を集め、時間の区分ごとの滞留時間・往復回数・ボール保持時間を出す | [kpi.md](kpi.md) |
| lint | 受け取り基準と遷移条件を判定し、知らせる | [status-design.md](status-design.md)、`lint/rules/` |
| AI | F1〜F19 の機能を、イベントを起点に動かす | [ai-functions.md](ai-functions.md) |
| 可視化 | 実績で `model/flow.yaml` の所要時間を置き換え、ビューアで見る | `viewer/` |

## 2. 設計の原則

1. **ツールには手を入れない**。既存のワークフローとステータスはそのまま使い、細かい状態は tasuki が持つ
2. **チケットのコメントを共通の通り道にする**。lint の結果、AI の提案、ゾーン間の受け渡しはすべてコメントで行う。コメントはどのツールにも必ずあり、記録として残る
3. **ゾーンのあいだはチケット経由でしか受け渡さない**。直営ゾーンとベンダーゾーンを直接つながない
4. **AI はステータスを動かさない**。提案をコメントに書くだけで、襷を渡すのは人
5. **止めるのではなく、見えるようにする**。強制は通知と KPI の公開で行い、遷移そのものは止めない（必要になった場合の選択肢は 7 章）

## 3. 影のステータス

既存のツールのステータスは粗いことが多く、「情報待ち」「環境枠待ち」「方針承認待ち」のような待ちの状態がない。ツールにステータスを足さない代わりに、tasuki が複数の信号から**影のステータス**（[status-design.md](status-design.md) の共通ステータス）を組み立てる。

```mermaid
flowchart LR
  S1["ツールのステータス変化"] --> E["状態推定エンジン"]
  S2["担当者の変化"] --> E
  S3["対象バージョンの設定"] --> E
  S4["コメント内の tasuki コマンド"] --> E
  S5["環境予約・会議予定（M365）"] --> E
  S6["tasuki 画面・Teams での操作"] --> E
  E --> SS[("影のステータス<br/>ボール保持組織・往復回数")]
```

| 共通ステータス | 主な信号 |
|---|---|
| WAIT_ACCEPT / TRIAGE | ツールの「新規」と、開発管理による最初のコメント・担当者設定 |
| WAIT_ASSIGN | 協力会社のグループに担当が移った時点から、協力会社の担当者が決まるまで |
| WAIT_INFO | `/tasuki 情報依頼` コマンドから、回答コメント（`/tasuki 回答` または宛先本人のコメント）まで |
| WAIT_ENV / WAIT_DEPLOY | 試験環境の予約（tasuki 画面または M365 の予約表にチケット番号を付ける）から、予約枠の開始まで |
| WAIT_JUDGE | 判定会議の議題に載った時点から、`/tasuki 判定` コマンドまで |
| WAIT_RELEASE | 対象バージョン（Fix Version）が設定された時点から、リリース判定まで |

### tasuki コマンド

ツールに項目を足さず、構造化した情報はコメントの 1 行目に書くコマンドで受け取る。プレーンテキストなので Redmine でも Jira でもそのまま使える。

```
/tasuki 情報依頼 宛先=起票者 項目=発生時刻,ジョブID,入力データの所在
/tasuki 回答
/tasuki 受け取り拒否 理由=必須情報不足 不足=再現手順
/tasuki 判定 結果=恒久対処 会議=2026-12-10故障判定
/tasuki 原因 分類=設計漏れ 混入工程=詳細設計
/tasuki 差し戻し 理由=テスト不足
```

コマンドを手で書くのが負担な場合は、tasuki の画面か Teams（Copilot Studio）から入力し、tasuki が本人の名前を明記したうえでコメントとして代理投稿する。

## 4. 全体構成

```mermaid
flowchart LR
  subgraph TRK["チケット管理ツール（手を入れない）"]
    RM[(Redmine)]
    JR[(Jira)]
  end

  subgraph DZ["直営ゾーン"]
    AD["Tracker Adapter<br/>読み取り＋コメント"]
    IN["Ingest<br/>差分ポーリング（＋任意で Webhook）"]
    SE["状態推定エンジン<br/>影のステータス"]
    ES[("Event Store")]
    MT["Metrics Engine"]
    LT["Lint Engine"]
    API["tasuki API"]
    UI["tasuki 画面<br/>ビューア・入力フォーム"]
    AR1["Agent Runner（直営）"]
    LOG[("試験環境ログ")]
    KB[("ナレッジ基盤")]
  end

  subgraph M365["M365"]
    CS["Teams / Copilot Studio"]
    CAL["予定表・環境予約"]
  end

  subgraph VZ["ベンダーゾーン"]
    AR2["Agent Runner（ベンダー）"]
    SRC[("ソースコード")]
  end

  RM & JR <--> AD
  AD --> IN --> SE --> ES --> MT
  CAL --> SE
  ES --> LT -- "コメント・通知" --> AD
  ES --> AR1 -- "コメント" --> AD
  AR1 --- LOG & KB
  API --- ES & MT & AD
  UI --> API
  CS -- "カスタムコネクタ" --> API
  AR2 -- "チケットAPI（ベンダー権限）" --> TRK
  AR2 --- SRC
```

| コンポーネント | 役割 |
|---|---|
| Tracker Adapter | ツールごとの差を吸収する唯一の層。チケット・履歴・コメントの読み取りと、コメントの書き込みだけを行う |
| Ingest | 更新日時による差分ポーリングを基本とし、Webhook が登録できる環境では併用して反応を速くする |
| 状態推定エンジン | 3 章の信号から影のステータス、ボール保持組織、往復回数を組み立てる。判定の規則は `mapping/` に置く |
| Event Store | 影のステータスの遷移、コマンド、lint の結果を追記型で保存する。最初は SQLite、複数チームで使う段階で PostgreSQL |
| Metrics Engine | 共通ステータスごとの滞留時間、往復回数、組織ごとのボール保持時間、差し戻し回数を出し、`metrics.json` として書き出す |
| Lint Engine | `lint/rules/` を評価し、結果をコメントと Teams の通知で返す |
| tasuki API・画面 | ビューア、コマンドの入力フォーム、Copilot Studio の接続口 |
| Agent Runner | ゾーンごとに 1 つ置き、イベントに応じて AI 機能を動かしてコメントで返す。コメントに `[tasuki:F7]` のような印を付け、AI 利用の記録（B4）を兼ねる |

## 5. 共通データモデル

ツールのカスタムフィールドに置いていた項目は、すべて tasuki の側で持つ。

```
Ticket          { id, tool, key, faultType, shadowStatus, toolStatus,
                  ballHolderOrg, loopCount, sendbackCount, fixVersion, aiUsed[] }
Signal          { ticketId, kind, at, actor, actorOrg, payload{} }
                  # kind: tool_status | assignee | version | command | reservation | meeting
ShadowTransition{ ticketId, from, to, at, cause(signalId) }
StepDuration    { ticketId, commonStatus, flowStep, category, hours }
LintResult      { ticketId, rule, result, notifiedAt }
AgentRun        { ticketId, function, zone, startedAt, finishedAt, commentRef }
```

## 6. Redmine と Jira の違い

外付けにしたことで、ツールの違いはアダプタの中だけになる。

| 観点 | Redmine | Jira Data Center | Jira Cloud（主対象） |
|---|---|---|---|
| 認証 | API キー | 個人アクセストークン（8.14 以降） | API トークン |
| 履歴の取得 | `issues/{id}.json?include=journals` | REST API v2 の `expand=changelog` | REST API v3 の changelog |
| 差分の取得 | `updated_on` で絞り込み | JQL の `updated >=` | 同左 |
| コメントの書き込み | `PUT issues/{id}.json` の notes | `POST issue/{key}/comment` | 同左 |
| Webhook（任意） | 7.0 以降の標準機能 | 管理画面の Webhook | 標準の Webhook |

tasuki はツールに何も組み込まないため、Jira が Cloud でも Data Center でも、違いはアダプタの認証と API のバージョンだけになる。Copilot Studio からは、どちらの場合も tasuki API を経由する。Cloud なら Microsoft 標準の Jira コネクタも使えるが、直接つなぐと AI 利用の記録（B4）や lint が tasuki を通らなくなるため使わない。

## 7. lint の強制方式

### 入口による違い

lint がどこまで効くかは、更新がどこから行われたかで変わる。

| 入口 | タイミング | できること |
|---|---|---|
| tasuki 画面・Teams（Copilot Studio） | 更新を確定する前 | lint をかけて止め、「再現手順とジョブ ID が足りないと思われます」のように指摘する。F2 で不足項目の質問を出し、その場で埋めてもらう。ツールの設定変更は不要 |
| ツールの直接操作（Jira・Redmine の画面） | 更新が起きた後 | 止められない。Webhook があれば数秒、ポーリングなら数分で検知し、コメントと Teams で知らせる |

方針は次のとおり。

1. 直接操作は禁止しない
2. tasuki 経由のほうが楽になるようにする（AI が下書きを埋める、必要な項目を聞く、Teams から一言で済む）
3. 直接操作の割合と、そのうち lint 違反だった割合を組織・プロジェクトごとに KPI として出す
4. 直接操作での違反が多い組織・プロジェクトに限り、後述のゲート方式を検討する

### 直接操作への効かせ方

直接操作に対しては、遷移を止めず、次の 3 段階で効かせる。

| 段階 | 仕組み | 例 |
|---|---|---|
| E1 その場で知らせる | 違反を検知したら、チケットにコメントし、ボールを持っている人に Teams で通知する | 必須情報が足りないまま受付に進んだ |
| E2 期限で上げる | 期限を超えた待ち、規定回数を超えた往復を PM にエスカレーションする | 情報待ちが 3 往復に達した |
| E3 見えるようにする | 違反率・往復回数・ボール保持時間を組織別にビューアと定例で公開する | 受け取り拒否率が協力会社ごとに見える |

E1〜E3 で足りない場合の選択肢として、ステータスの変更権限を API 用アカウントだけに絞り、遷移はすべて tasuki 画面・Teams から行う「ゲート方式」がある。強制力は最も強いが、ツールの権限設定を変えることになり、現場の操作も変わるため、外付けの方針で唯一の例外になる。違反が E1〜E3 で減らないことを確認してから、対象を絞って検討する。

検知後に API で元のステータスへ自動で戻す方法もあるが、ワークフローに逆向きの遷移がなければ実行できず、現場の混乱も大きいため採用しない。

## 8. 実行ゾーンとデータ境界（B2）

| ゾーン | 置くもの | 触れるデータ | 渡し方 |
|---|---|---|---|
| 直営ゾーン | tasuki 本体、Agent Runner（直営） | チケット、試験環境のログ、ナレッジ基盤、M365 | ログの要約（F7）はマスキングしてからコメントに書く。生ログは添付しない |
| ベンダーゾーン | Agent Runner（ベンダー） | ソースコード、チケット（ベンダー用アカウントで読める範囲） | 解析結果（F6・F9・F11）をコメントに書く |

- 2 つのゾーンのあいだに直接の通信路を作らない。受け渡しはすべてチケット上に残る
- 協力会社は同じチケット管理ツールに直接アカウントを持つため、ベンダー側の Agent Runner はそのアカウントの権限で API を読む
- LLM の呼び出し先はゾーンごとに決める

### LLM と M365 の使い分け

| 役割 | 担い手 |
|---|---|
| イベント駆動の自動処理（F1〜F4、F7、F8、F16、F18、F19） | Agent Runner（コード）から Claude などの API を呼ぶ |
| 人が話しかける窓口、コマンドの入力、判定会議の準備（F12） | Teams の Copilot Studio エージェント（tasuki API をカスタムコネクタで呼ぶ） |
| コードを読む解析（F6、F9、F11、F13、F15、F17） | ベンダーゾーンの Claude Code／GitHub Copilot |

## 9. AI 機能の起動

影のステータスへの遷移をきっかけに動き、結果はコメントで返す。

| きっかけ | 動く機能 | ゾーン |
|---|---|---|
| 起票された | F3 起票支援、F1 受け取り基準 lint | 直営 |
| F1 が不合格 | F2 不足情報の質問生成 | 直営 |
| TRIAGE に入る | F4 トリアージ | 直営 |
| INVESTIGATING に入る | F6 故障解析 | ベンダー |
| `/tasuki 情報依頼` | F7 境界越えのログ要約、F8 ログ取得手順 | 直営 |
| REPRODUCING を出る | F9 ログ解析 | ベンダー |
| WAIT_SPEC に入る | F10 仕様照合 | 直営 |
| PLANNING に入る | F11 影響分析（himotoki 連携） | ベンダー |
| 判定会議の議題に載る | F12 判定資料の生成 | 直営 |
| FIXING に入る | F13 修正・テスト生成 | ベンダー |
| REVIEW に入る | F15 AI レビュー（F14 の静的解析は CI 側） | ベンダー |
| `/tasuki 原因` | F16 原因分類チェック | 直営 |
| RETEST に入る | F17 回帰テストの選定 | ベンダー |
| リリース判定の前 | F18 リリース判定 lint、F12 | 直営 |
| クローズされた | F19 品質記録 | 直営 |

## 10. リポジトリ構成（予定）

```
tasuki/
├─ model/flow.yaml
├─ mapping/              redmine.yaml, jira.yaml（ツールのステータス→影のステータスの規則）
├─ lint/rules/
├─ packages/
│  ├─ core/             共通モデル、状態推定、Lint Engine、Metrics Engine（TypeScript）
│  ├─ adapter-redmine/
│  ├─ adapter-jira/
│  ├─ ingest/           差分ポーリングと Webhook 受信
│  ├─ api/              tasuki API（画面・Copilot Studio の接続口）
│  └─ agent-runner/     ゾーンごとに配置
├─ viewer/
└─ docs/
```

## 11. 段階導入

| フェーズ | やること | ツールに求めること |
|---|---|---|
| P0 計測 | 読み取り専用のポーリング、ツールのステータスだけで粗い計測 | 読み取り用アカウント |
| P1 影のステータス | tasuki コマンド、環境予約・会議予定の取り込み、往復回数とボール保持の計測 | コメント書き込み |
| P2 事後 lint | E1〜E3 の通知・エスカレーション・公開 | 同上 |
| P3 往復対策の AI | 直営ゾーンで F2・F3・F4・F7、Copilot Studio の窓口 | 同上 |
| P4 解析系の AI | ベンダーゾーンで F6・F9・F11・F13（B2 の合意後） | ベンダー用アカウント |

## 12. 決定事項と未決事項

決定事項

- ツールのワークフロー、カスタムフィールド、プラグイン、Automation、Forge は使わず外付けにする
- Redmine：問題なし。Jira：ドメインに Atlassian が見えるため Cloud と思われる（`*.atlassian.net` で確定）
- 協力会社は同じチケット管理ツールに直接アカウントを持つ
- LLM は Copilot または Claude。直営ゾーンは M365（Copilot、Copilot Studio）も利用可

未決事項

- 既存のツールのステータスと担当者の運用（影のステータスをどこまで推定できるかが決まる）
- 試験環境の予約をどこで管理しているか（M365 の予定表、Excel、専用ツール）
- 判定会議の議題・結果をどこに残しているか
- ベンダーゾーンで使う LLM の契約主体と、データの持ち出し条件
