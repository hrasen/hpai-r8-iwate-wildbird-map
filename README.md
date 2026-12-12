# 岩手県 野鳥の鳥インフルエンザ検出状況マップ（市町村別）

令和8年シーズン（2026〜2027）における岩手県内の野鳥の鳥インフルエンザ検出状況を、岩手県33市町村ごとに地図および一覧表で表示する静的サイト・自動更新パイプラインです。

## 一次情報・出典

- **岩手県**: [令和8年度 野鳥における高病原性鳥インフルエンザ検出状況](https://www.pref.iwate.jp/kurashikankyou/shizen/yasei/1049896/1102666.html)
- **環境省**: [高病原性鳥インフルエンザに関する情報（令和8（2026）年シーズンの野鳥における鳥インフルエンザ発生状況 PDF）](https://www.env.go.jp/nature/dobutsu/bird_flu/)
- **地図タイル**: [国土地理院 淡色地図](https://maps.gsi.go.jp/development/ichiran.html)
- **行政区域境界データ**: [国土数値情報 行政区域データ（N03-2023、2023年1月1日時点）](https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-N03-v3_1.html)（岩手県33市町村）

> **注意**: 野鳥監視重点区域（回収地点から半径10km）は正確な回収地点が非公表のため、地図上に円は描画せず、指定日・解除日（予定／解除を区別）を文字で表示しています。

## ファイル構成

| ファイル | 役割 |
|---|---|
| `common.py` | 共通定数、CJK部首補助文字の正規化、シーズン日付・重点区域解除日解析、岩手県33市町村マスタ、アトミック書き込み |
| `iwate_parse.py` | 岩手県HTML表（9列厳密検証）と環境省ページ・PDF（17列見出し名前解決、陰性`－`行含む）のパーサ |
| `iwate_monitor.py` | 両一次情報の突合・状態分類・食い違い保持・`manual_overrides.json`マージ・厳格フェイルセーフ検証・`index.html`生成 |
| `iwate_map_template.html` | Leaflet 1.9.4 内蔵の地図テンプレート（PC・iPhone 縦横/320px・iPad 対応） |
| `iwate_municipalities.geojson` | 岩手県33市町村の境界データ（国土数値情報 N03-2023） |
| `manual_overrides.json` | 人が確認した注記・補足リンク（`iwate_monitor.py` は読み取り専用で参照し、上書き・削除しない） |
| `iwate_r8_wildbird_data.json` | 生成された最新データ（`meta` と `cases`） |
| `iwate_state.json` | 監視状態ファイル（`data_hash`、`updated_at`、`checked_at` 等） |
| `index.html` | 生成された公開用単一HTML（データ・GeoJSON・Leaflet内蔵） |
| `.github/workflows/update-iwate-wildbird-map.yml` | GitHub Actions による毎時25分（JST）自動更新＋GitHub Pages（`deploy-pages`）公開ワークフロー |
| `tools/verify-iwate.py` | バックエンド全27シナリオ自動試験（隔離 `%TEMP%` 実行） |
| `tools/verify-map.js` | Playwright Chromium 6画面＋複数件候補ポップアップ検証 |
| `tools/verify-webkit.mjs` | Playwright WebKit 5画面実タップ＋複数件候補ポップアップ検証 |

## 手動確認値（`manual_overrides.json`）の使い方

自動取得した値とは別に、報道発表資料等で人が確認した注記や補足リンクを追記できます。`iwate_monitor.py` は `manual_overrides.json` を**読み取り専用**でマージし、自動更新で上書き・削除することはありません。

### 照合キーの形式と優先順位（無状態・毎回独立評価）

`manual_overrides.json` の `cases` にあるすべてのエントリは、前回出力に依存せず**毎回独立（無状態）**で今回の事例一覧と照合されます。

- **正式な永続キー（自動引き継ぎ対象）**:
  1. `moe:<国内例目>`（確定時。例: `moe:60`）— 最優先
  2. `pref:<県No.>`（県No.あり時。例: `pref:1`）— 確定昇格後も `pref_no` が残るため自動維持されます
- **一時的な属性キー（今回1件一致時のみ有効）**:
  - `case:<市町村コード>:<回収日>:<種名>`（例: `case:03201:2026-12-09:オオハクチョウ`）
  - 旧形式3項目キー `<市町村コード>:<回収日>:<種名>`（例: `03201:2026-12-09:オオハクチョウ`）
  - 過去互換の末尾連番付き `case:<市町村コード>:<回収日>:<種名>:<連番>`（並び順の連番 `:1` 等は照合に一切使わず、3項目属性として評価します）
  - 属性キーは**今回の入力で `(市町村コード, 回収日, 種名)` がちょうど1件に一致する間だけ**表示に適用されます。
  - **0件一致または2件以上一致**の場合は適用せず、**毎回の実行で必ず** Actions ログ（`WARNING`）および生成データの `meta.warnings` に「要確認」警告を出力します。番号が公表されたら `moe:<国内例目>` または `pref:<県No.>` キーに書き換えてください。
- 同一事例に複数のキーが一致した場合は `moe:` > `pref:` > 属性キー の優先順で1つだけ適用し、使用されなかった重複キーも「要確認」として通知します。

### 1対1照合・表示キー一意性・`meta.warnings` 仕様

- 県公表と環境省公表の突合は、入力表の並び順に依存しない**厳密な1対1照合**で行います。指定日や羽数などの比較項目が片方空欄の候補も「一致しうる候補」として除外せず、互いに唯一の互換相手でない場合は推測結合を保留して県のみ・環境省のみの別件として残します。
- 表示・DOM識別用の現行 `key` は確定事例が `moe:<国内例目>`、県No.あり未確定が `pref:<県No.>`、環境省のみ未確定が `case:<市町村コード>:<回収日>:<種名>` となり、同一キー重複時は `#dup2` / `#2` 等を付与してファイル全体での厳密な一意性を保証します（これらのサフィックスは手動注記の照合には使用しません）。
- 環境省の国内例目が複数件で重複している場合は、手動設定の有無にかかわらず `meta.warnings` に「要確認」警告を出力します。
- 複数候補の突合保留、国内例目の重複、手動注記の0件／複数件一致・重複キーが発生した場合は、`manual_overrides.json` を変更せずに Actions ログ（`WARNING`）および `iwate_r8_wildbird_data.json` / 埋め込み `META` の **`meta.warnings`**（問題なければ空配列 `[]`）に「要確認」メッセージを出力します。

```json
{
  "cases": {
    "pref:1": {
      "note": "岩手県報道発表資料で確認した補足事項。",
      "links": [
        { "label": "岩手県 報道発表資料", "url": "https://www.pref.iwate.jp/..." }
      ],
      "verified_at": "2026-12-11"
    }
  }
}
```

## ローカル実行・表示確認・自動試験手順

### 1. 最新データの取得と `index.html` 再生成

```powershell
.\.venv\Scripts\python.exe iwate_monitor.py --force
# 変化なし再実行（updated_at は維持され checked_at のみ更新される）
.\.venv\Scripts\python.exe iwate_monitor.py
```

生成された `index.html` はブラウザで直接開く（`file://`）だけで動作します。

### 2. 自動試験の実行

```powershell
# バックエンド全27シナリオ試験（隔離 %TEMP% 実行・本番ファイル非破壊）
.\.venv\Scripts\python.exe tools\verify-iwate.py

# 実ブラウザ検証（Chromium 6画面 + 複数件フィクスチャ）
node tools\verify-map.js

# 実ブラウザ検証（WebKit 5画面実タップ + 複数件フィクスチャ）
node tools\verify-webkit.mjs
```

## GitHub Actions 自動更新・フェイルセーフ仕様

- 毎時25分（JST）および手動実行（`workflow_dispatch`）で `python iwate_monitor.py` を実行します。
- 変化がない回でも最終確認日時（`meta.checked_at`）を更新し、`index.html`・`iwate_r8_wildbird_data.json`・`iwate_state.json` をコミット・GitHub Pages へデプロイします。
- 岩手県ページまたは環境省ページ／PDFの取得失敗、表構造の変化、PDF破損、既出公表番号（国内例目・県内例目・県No.）の欠損、または無番号行数の欠損を検知した場合は**非0終了**し、既存データを1バイトも書き換えず、後続のコミット・公開も自動停止します。
- 回をまたいだ事例の同一視は公表番号（国内例目・県内例目・県No.）のみで行い、番号のない行（未採番疑い・番号「－」陰性行）は毎回その回の一次資料から再構築します（過去の `pref_no` や `pref_removed` は番号のある陰性化事例のみ引き継ぎます）。
