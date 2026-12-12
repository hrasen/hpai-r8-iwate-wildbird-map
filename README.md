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
| `tools/verify-iwate.py` | バックエンド全18シナリオ自動試験（隔離 `%TEMP%` 実行） |
| `tools/verify-map.js` | Playwright Chromium 6画面＋複数件候補ポップアップ検証 |
| `tools/verify-webkit.mjs` | Playwright WebKit 5画面実タップ＋複数件候補ポップアップ検証 |

## 手動確認値（`manual_overrides.json`）の使い方

自動取得した値とは別に、報道発表資料等で人が確認した注記や補足リンクを追記できます。`iwate_monitor.py` は `manual_overrides.json` を**読み取り専用**でマージし、自動更新で上書き・削除することはありません。

### 照合キーの形式と優先順位

- **推奨（新形式）**:
  1. `moe:<国内例目>`（確定時。例: `moe:60`）
  2. `pref:<県No>`（県No.あり時。例: `pref:1`）
  3. `case:<市町村コード>:<回収日>:<種名>:<連番>`（未確定時の安定キー。例: `case:03201:2026-12-09:オオハクチョウ:1`）
  4. 1対1照合で特定された前回対応レコードの `key` および過去キー履歴（`key_aliases`）
- **後方互換（旧形式3項目キー）**:
  - `<市町村コード>:<回収日>:<種名>`（例: `03201:2026-12-09:オオハクチョウ`）
  - 今回の全事例のうち `(市町村コード, 回収日, 種名)` が**ちょうど1件（一意）**に一致する場合のみ互換適用します（新形式のより具体的なキーが設定済みの場合は新形式を優先）。
  - 同じ `(市町村コード, 回収日, 種名)` の事例が**2件以上**ある場合は推測適用せず、Actions ログ（`WARNING`）および生成データの `meta.warnings` に「要確認」警告を出力します。

### 1対1照合とキー非再利用・`meta.warnings` 仕様

- 県公表と環境省公表の突合、および前回データとの対応づけは、入力表の並び順に依存しない**厳密な1対1照合**で行います。同一属性の候補が複数あって一意に区別できない場合は推測結合せず、県のみ・環境省のみの別件として残します。
- 現行 `key` と過去キー履歴（`key_aliases`）はファイル全体で1事例だけが所有し、確定昇格後の旧キーが別事例へ再利用されることはありません。
- 複数候補の突合保留、曖昧なため手動注記を引き継げなかったケース、同一手動キーの複数一致、または旧形式3項目キーの複数該当が発生した場合は、`manual_overrides.json` を変更せずに Actions ログ（`WARNING`）および `iwate_r8_wildbird_data.json` / 埋め込み `META` の **`meta.warnings`**（問題なければ空配列 `[]`）に「要確認」メッセージを出力します。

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
# バックエンド全18シナリオ試験（隔離 %TEMP% 実行・本番ファイル非破壊）
.\.venv\Scripts\python.exe tools\verify-iwate.py

# 実ブラウザ検証（Chromium 6画面 + 複数件フィクスチャ）
node tools\verify-map.js

# 実ブラウザ検証（WebKit 5画面実タップ + 複数件フィクスチャ）
node tools\verify-webkit.mjs
```

## GitHub Actions 自動更新・フェイルセーフ仕様

- 毎時25分（JST）および手動実行（`workflow_dispatch`）で `python iwate_monitor.py` を実行します。
- 変化がない回でも最終確認日時（`meta.checked_at`）を更新し、`index.html`・`iwate_r8_wildbird_data.json`・`iwate_state.json` をコミット・GitHub Pages へデプロイします。
- 岩手県ページまたは環境省ページ／PDFの取得失敗、表構造の変化、PDF破損、既存確定・陰性事例の消失を検知した場合は**非0終了**し、既存データを1バイトも書き換えず、後続のコミット・公開も自動停止します。
