# アーキテクチャ設計（Redmine / Jira）

対象のチケット管理ツールは、まず Redmine と Jira の 2 つ。Jira は Data Center（インターネット経由で到達可能）を主対象とし、将来のクラウド移行に備えて Cloud も同じアダプタで扱えるようにする。

## 1. 目的

tasuki がチケット管理ツールの上で実現するのは次の 4 つ。

| 能力 | 中身 | 関係するドキュメント |
|---|---|---|
| 計測 | ステータスの遷移を集め、時間の区分ごとの滞留時間・往復回数・ボール保持時間を出す | [kpi.md](kpi.md) |
| lint | 受け取り基準と遷移条件を判定し、止めるか知らせる | [status-design.md](status-design.md)、`lint/rules/` |
| AI | F1〜F19 の機能を、チケットのイベントを起点に動かす | [ai-functions.md](ai-functions.md) |
| 可視化 | 実績で `model/flow.yaml` の所要時間を置き換え、ビューアで見る | `viewer/` |

## 2. 設計の原則

1. **チケットが襷そのもの**。正しい状態はチケット管理ツールにだけ置き、tasuki は派生データ（遷移履歴、集計、lint の結果）だけを持つ
2. **ゾーンのあいだはチケット経由でしか受け渡さない**。直営ゾーンとベンダーゾーンをネットワークで直接つながない。ログの要約もコードの解析結果も、チケットのコメントとして渡す
3. **AI はステータスを動かさない**。AI は提案をコメントに書くだけで、襷を渡すのは人。lint だけが遷移を止められる
4. **ツールの違いはアダプタで吸収する**。lint・計測・AI の中身は、共通ステータス（status-design.md）の上で一度だけ書く
5. **先に読むだけ、後から止める**。最初は読み取り専用で計測し、事前ブロックは効果が確認できたルールだけに入れる

## 3. 全体構成

```mermaid
flowchart LR
  subgraph TRK["チケット管理ツール（正）"]
    RM[(Redmine)]
    JR[(Jira)]
  end

  subgraph DZ["直営ゾーン"]
    AD["Tracker Adapter<br/>redmine / jira"]
    IN["Ingest<br/>Webhook受信＋差分ポーリング"]
    MP["Status Mapper<br/>ツールのステータス→共通ステータス"]
    ES[("Event Store<br/>遷移履歴")]
    MT["Metrics Engine<br/>滞留・往復・ボール保持"]
    LT["Lint Engine<br/>lint/rules を評価"]
    AR1["Agent Runner（直営）<br/>F2 F3 F4 F7 F8 F10 F12 F16 F18 F19"]
    VW["Viewer<br/>flow.yaml＋実績"]
    LOG[("試験環境ログ")]
    KB[("ナレッジ基盤 B1<br/>過去故障・設計書")]
  end

  subgraph VZ["ベンダーゾーン"]
    AR2["Agent Runner（ベンダー）<br/>F6 F9 F11 F13 F15 F17"]
    SRC[("ソースコード")]
  end

  LLM["LLM エンドポイント"]

  RM & JR <--> AD
  AD --> IN --> MP --> ES --> MT --> VW
  ES --> LT
  LT -- "コメント・ラベル" --> AD
  ES -- "起動イベント" --> AR1
  AR1 -- "結果をコメント" --> AD
  AR1 --- LOG
  AR1 --- KB
  AR2 -- "チケットAPI（ベンダー権限）" --> TRK
  AR2 --- SRC
  AR1 & AR2 --> LLM
```

### コンポーネント

| コンポーネント | 役割 |
|---|---|
| Tracker Adapter | ツールごとの差を吸収する唯一の層。チケット・履歴の取得、コメント・項目・ラベルの書き込み、イベントの受信を行う |
| Ingest | Webhook を受け、取りこぼしに備えて更新日時による差分ポーリングでも突き合わせる。ツールのイベントを `TransitionEvent` に正規化する |
| Status Mapper | `mapping/redmine.yaml`・`mapping/jira.yaml` に従い、ツールのステータスを共通ステータスと `flow.yaml` の工程に対応づける |
| Event Store | 遷移、ボール保持組織の変化、遷移時点の項目値を追記型で保存する。最初は SQLite、複数チームで使う段階で PostgreSQL |
| Metrics Engine | 共通ステータスごとの滞留時間、時間区分ごとの合計、往復回数、組織ごとのボール保持時間、差し戻し回数を出す。結果を `metrics.json` として書き出し、ビューアが `flow.yaml` の仮置き値を置き換えて表示する |
| Lint Engine | `lint/rules/` を評価する。事前ブロックの実装（後述）からも同じルールを呼ぶ |
| Agent Runner | ゾーンごとに 1 つ置く。イベントに応じて AI 機能を動かし、結果をコメントに書く。コメントには `[tasuki:F7]` のような印を付け、AI 利用の記録（B4）を兼ねる |

## 4. 共通データモデル

```
Ticket          { id, tool, key, faultType, commonStatus, ballHolderOrg,
                  loopCount, sendbackCount, fixVersion, aiUsed[] }
TransitionEvent { ticketId, from, to, at, actor, actorOrg, fields{} }
StepDuration    { ticketId, commonStatus, flowStep, category, hours }
LintResult      { ticketId, rule, transition, result, enforce, at }
AgentRun        { ticketId, function, zone, startedAt, finishedAt, commentRef }
```

`StepDuration` を工程ごとに集計した値が、そのまま `flow.yaml` の `hours` の実績になる。

## 5. Redmine と Jira の違い

| 観点 | Redmine | Jira Data Center（主対象） | Jira Cloud（移行後） |
|---|---|---|---|
| イベント | 7.0 以降は標準の Webhook（チケットなど）。6.x 以前は redmine_webhook プラグインか、更新日時による差分ポーリング | 管理画面の Webhook | 標準の Webhook |
| 認証 | API キー | 個人アクセストークン（PAT、8.14 以降） | API トークン／OAuth |
| 遷移履歴 | `issues/{id}.json?include=journals` の journals から status_id の変化を読む | REST API v2 の `expand=changelog` | `/rest/api/3/issue/{key}/changelog` |
| 必須項目の事前ブロック | ワークフローの「フィールドに対する権限」で、ステータス×ロールごとに必須にできる | 標準の「フィールド必須」バリデーター | 同左 |
| 複雑な条件の事前ブロック | Redmine プラグイン（Ruby）を作る。作らない場合は事後検知 | 導入済みのアドオン（ScriptRunner など）があれば使う。新規開発はしない（後述） | Forge の `jira:workflowValidator`（会社管理プロジェクトのみ） |
| ボール保持組織 | リスト型カスタムフィールド。担当者にグループを割り当てる設定も使える | 選択型カスタムフィールド | 選択型カスタムフィールド。Automation で担当者から自動設定もできる |
| 往復回数 | tasuki が数えて数値カスタムフィールドに書き戻す | 同左 | 同左（Automation でも数えられる） |
| リリースの束ね | 対象バージョン | Fix Version | Fix Version |
| 協力会社の閲覧範囲 | ロールとプロジェクトの権限 | 権限スキームと課題セキュリティ | 同左 |
| 配置 | オンプレミス。tasuki も同じネットワークに置ける | インターネット経由で到達できるため、tasuki の置き場所は自由。Webhook の受け口は Jira から届く場所に置く | Webhook の受け口を外から届く場所に置く |

### Jira Data Center の扱い

Atlassian は Data Center 製品のサポート終了を 2029 年 3 月 28 日と発表しており、Marketplace への新しい Data Center アプリの登録も 2025 年 12 月で締め切られている。そのため次の方針を取る。

- Data Center 向けの事前ブロック（T2）は新規に作らない。T1（標準の必須化）と T3（事後検知）だけで運用する
- アダプタは REST API v2（Data Center）と v3（Cloud）の両方に対応させ、クラウド移行時はアダプタの切り替えと Forge バリデーターの追加だけで済むようにする
- Microsoft の Power Automate／Copilot Studio 標準の Jira コネクタは Jira Cloud 向けで、Data Center の PAT では認証できない。M365 側から Jira を触る場合は、Jira に直接つながず tasuki の API を経由する（7 章）

## 6. lint の強制方式

ルールの中身は `lint/rules/` に 1 つだけ持ち、強制の仕方を 3 段階に分ける。

| 段階 | 仕組み | 向いているルール |
|---|---|---|
| T1 ツール標準の必須化 | Redmine のフィールド権限、Jira の標準バリデーター | 単純な必須項目（差し戻し理由、却下理由区分、対象バージョン） |
| T2 事前ブロック | Redmine：プラグイン／Jira DC：導入済みアドオンがある場合のみ／Jira Cloud：Forge バリデーター | 故障の種類で変わる受け取り基準（F1）、受け取り拒否の禁止、判定会議 ID の必須化 |
| T3 事後検知 | Webhook → Lint Engine → コメントとラベル（`tasuki:lint-NG`）で通知 | 上記以外すべて。往復回数のエスカレーション、AI による妥当性判定（F16）、バージョン全件の再テスト確認（F18） |

最初は T1 と T3 で始め、事後検知で違反が多いと分かったルールだけを T2 に上げる。T3 では遷移を自動で戻さない（現場の混乱が大きいため）。

Lint Engine は TypeScript で書く。Forge のバリデーターも JavaScript／TypeScript なので、T2 と T3 で同じ判定コードを使える。Redmine プラグインからは、Lint Engine を HTTP で呼ぶ形にする。

## 7. 実行ゾーンとデータ境界（B2）

| ゾーン | 置くもの | 触れるデータ | 渡し方 |
|---|---|---|---|
| 直営ゾーン | Agent Runner（直営）、Lint Engine、計測一式 | チケット、試験環境のログ、ナレッジ基盤 | ログの要約（F7）はマスキングしてからチケットのコメントに書く。生ログはチケットに添付しない |
| ベンダーゾーン | Agent Runner（ベンダー） | ソースコード、チケット（ベンダー権限で読める範囲だけ） | 解析結果（F6・F9・F11）をチケットのコメントに書く |

- 2 つのゾーンのあいだに直接の通信路を作らない。受け渡しはすべてチケット上に残るので、何がいつ誰に渡ったかが監査できる
- マスキングの規則（個人情報、顧客データ、認証情報）は直営ゾーンで持ち、F7 の出力に必ず適用する
- LLM の呼び出し先はゾーンごとに決める。データの持ち出し条件が違うため、同じエンドポイントを前提にしない
- 協力会社は同じチケット管理ツールに直接アカウントを持つため、ベンダー側の Agent Runner はベンダー用アカウントの権限でチケット API を直接読む（同期の仕組みは不要）

### LLM と M365 の使い分け

直営ゾーンでは M365（Copilot、Copilot Studio）と Claude、ベンダーゾーンでは Copilot か Claude を使う想定。役割を次のように分ける。

| 役割 | 担い手 | 理由 |
|---|---|---|
| イベント駆動の自動処理（F1〜F4、F7、F8、F16、F18、F19） | Agent Runner（コード）から Claude などの API を呼ぶ | Webhook を起点に確実に動かし、マスキングや lint と同じ処理系に置くため |
| 人が話しかける窓口（チケットの状況確認、判定会議の準備、品質分析の深掘り） | Copilot Studio のエージェント（Teams） | 直営のメンバーが普段使う場所で使え、議事録や会議資料（F12）を M365 側に残せるため |
| コードを読む解析（F6、F9、F11、F13、F15、F17） | ベンダーゾーンの Agent Runner から Claude Code／GitHub Copilot | ソースコードがベンダー環境にあり、外に出さずに済むため |

Copilot Studio からは Redmine・Jira に直接つながず、tasuki の API を 1 本のカスタムコネクタとして呼ぶ。こうすると、ツールの違いや Jira Data Center の認証の問題を Copilot Studio 側で抱えずに済み、AI 利用の記録（B4）もすべて tasuki に集まる。

```mermaid
flowchart LR
  T["Teams / Copilot Studio"] -- "カスタムコネクタ" --> API["tasuki API"]
  API --> ES[("Event Store・Metrics")]
  API --> AD["Tracker Adapter"]
  AD --> RM[(Redmine)] & JR[(Jira DC)]
```

## 8. AI 機能の起動

Agent Runner は共通ステータスへの遷移をきっかけに動く。結果はコメントで返し、ステータスは動かさない。

| きっかけ | 動く機能 | ゾーン |
|---|---|---|
| NEW に入る | F3 起票支援、F1 受け取り基準 lint | 直営 |
| F1 が不合格 | F2 不足情報の質問生成 | 直営 |
| TRIAGE に入る | F4 トリアージ | 直営 |
| INVESTIGATING に入る | F6 故障解析 | ベンダー |
| WAIT_INFO に入る | F7 境界越えのログ要約、F8 ログ取得手順 | 直営 |
| REPRODUCING を出る | F9 ログ解析 | ベンダー |
| WAIT_SPEC に入る | F10 仕様照合 | 直営 |
| PLANNING に入る | F11 影響分析（himotoki 連携） | ベンダー |
| WAIT_JUDGE に入る | F12 判定資料の生成 | 直営 |
| FIXING に入る | F13 修正・テスト生成 | ベンダー |
| REVIEW に入る | F15 AI レビュー（F14 の静的解析は CI 側） | ベンダー |
| APPROVAL を出る | F16 原因分類チェック | 直営 |
| RETEST に入る | F17 回帰テストの選定 | ベンダー |
| RELEASE_APPROVAL に入る | F18 リリース判定 lint、F12 | 直営 |
| CLOSED に入る | F19 品質記録 | 直営 |

## 9. リポジトリ構成（予定）

```
tasuki/
├─ model/flow.yaml
├─ mapping/              redmine.yaml, jira.yaml（ステータス・項目IDの対応表）
├─ lint/rules/
├─ packages/
│  ├─ core/             共通モデル、Lint Engine、Metrics Engine（TypeScript）
│  ├─ adapter-redmine/
│  ├─ adapter-jira/
│  ├─ ingest/           Webhook受信と差分ポーリング
│  └─ agent-runner/     ゾーンごとに配置
├─ integrations/
│  ├─ jira-forge/       T2 事前ブロック（Forge バリデーター）
│  └─ redmine-plugin/   T2 事前ブロック（Ruby、Lint Engine を HTTP で呼ぶ）
├─ viewer/
└─ docs/
```

## 10. 段階導入

| フェーズ | やること | 成果 |
|---|---|---|
| P0 計測 | マッピング定義、読み取り専用の Ingest（ポーリング）、Metrics Engine | 実績の所要時間で `flow.yaml` を置き換えたビューア |
| P1 事後 lint | T1 の必須化、T3 の事後検知、ボール保持組織と往復回数の自動記録 | やり取り KPI の計測開始 |
| P2 往復対策の AI | 直営ゾーンで F2・F3・F4・F7 | 往復回数と受け取り拒否率の変化 |
| P3 解析系の AI | ベンダーゾーンで F6・F9・F11・F13（B2 の合意後） | AI 効果 KPI・AI 品質 KPI |
| P4 事前ブロック | 違反の多いルールだけを T2 へ | 受け取り拒否と承認漏れの解消 |

## 11. 決定事項と未決事項

決定事項

- Redmine：バージョン・プラグイン導入とも問題なし
- Jira：Data Center と思われ、インターネット経由で到達できる（URL が `*.atlassian.net` でなければ Data Center）
- 協力会社：同じチケット管理ツールに直接アカウントを持つ
- LLM：Copilot または Claude。直営ゾーンは M365（Copilot、Copilot Studio）も利用可

未決事項

- Jira Data Center のバージョン（PAT が使える 8.14 以上か）と、ScriptRunner などのアドオンが入っているか
- Jira のクラウド移行の予定（2029 年のサポート終了までの計画）
- ベンダーゾーンで使う LLM の契約主体（自社が用意するか、協力会社の契約か）と、データの持ち出し条件
- 既存ワークフローをどこまで変えてよいか（待ちステータスの追加が通るか）
