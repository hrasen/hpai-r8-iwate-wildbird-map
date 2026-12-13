// Chromium automated DOM, responsive, polygon, popup & multi-case verification.
// Usage: node tools/verify-map.js
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const { pathToFileURL } = require('node:url');

const root = path.resolve(__dirname, '..');
const htmlPath = path.join(root, 'index.html');
const jsonPath = path.join(root, 'iwate_r8_wildbird_data.json');
const geoPath = path.join(root, 'iwate_municipalities.geojson');

function loadPlaywright() {
  const candidates = [
    process.env.PLAYWRIGHT_CORE_PATH,
    'playwright-core',
    'playwright',
    'C:/Users/hiaki isikawa/AppData/Local/npm-cache/_npx/e41f203b7505f1fb/node_modules/playwright-core',
  ].filter(Boolean);
  for (const c of candidates) {
    try {
      return require(c);
    } catch {}
  }
  throw new Error('playwright-core not found');
}

process.env.PLAYWRIGHT_BROWSERS_PATH ||= 'C:/Users/hiaki isikawa/AppData/Local/ms-playwright';
process.env.PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD = '1';

// =========================================================================
// Part 1: Static data consistency checks
// =========================================================================
const html = fs.readFileSync(htmlPath, 'utf8');
const jsonData = JSON.parse(fs.readFileSync(jsonPath, 'utf8'));
const geoData = JSON.parse(fs.readFileSync(geoPath, 'utf8'));

for (const [name, expected, jsVar] of [
  ['DATA', jsonData.cases, 'DATA'],
  ['META', jsonData.meta, 'META'],
  ['GEOJSON', geoData, 'IWATE_GEOJSON'],
]) {
  const m = html.match(new RegExp('/\\* ' + name + '_START \\*/([\\s\\S]*?)/\\* ' + name + '_END \\*/'));
  assert(m, `${name}_START..${name}_END block missing in index.html`);
  const val = JSON.parse(vm.runInNewContext(m[1] + ';JSON.stringify(' + jsVar + ')'));
  assert.deepStrictEqual(val, expected, `Embedded ${name} does not match source JSON`);
}
assert.equal(geoData.features.length, 33, 'GeoJSON must contain 33 Iwate municipalities');
assert(!html.includes('L.circle('), 'index.html must not contain L.circle(');
console.log('[PASS] Part 1: Embedded DATA / META / GEOJSON (33 municipalities) match source files');

// Build a temporary multi-case fixture (2 cases in Morioka) in %TEMP%
function buildMultiCaseFixture() {
  const baseCase = jsonData.cases[0];
  const case2 = {
    ...baseCase,
    key: 'moe:61',
    status: 'confirmed',
    status_label: '高病原性確定',
    collection_date: '2026-12-12',
    collection_date_display: '12月12日',
    species: 'ハシブトガラス',
    moe_case_no: 61,
    moe_case_no_raw: '61例目',
    pref_no: '2',
    final_result: 'H5N1亜型高病原性',
  };
  const multiCases = [baseCase, case2];
  const dataJs = 'const DATA = ' + JSON.stringify(multiCases).replace(/<\//g, '<\\/') + ';';
  const multiHtml = html.replace(
    /\/\* DATA_START \*\/[\s\S]*?\/\* DATA_END \*\//,
    `/* DATA_START */\n${dataJs}\n/* DATA_END */`
  );
  const tmpFile = path.join(os.tmpdir(), `iwate-multi-fixture-${Date.now()}.html`);
  fs.writeFileSync(tmpFile, multiHtml, 'utf8');
  return tmpFile;
}

// Build a synthetic fixture with municipality/count/zone discrepancies, unpublished rare species, and negative-only muni
function buildDiscrepancyFixture() {
  const baseCase = jsonData.cases[0];
  const discCase = {
    ...baseCase,
    key: 'moe:60',
    status: 'confirmed',
    status_label: '高病原性確定',
    moe_case_no: 60,
    moe_case_no_raw: '60例目',
    pref_no: '1',
    discrepancies: {
      municipality: { label: '市町村', pref: '滝沢市', moe: '盛岡市' },
      positive_count: { label: '陽性羽数（陽性個体数）', pref: '2羽', moe: '1羽' },
      zone_lifted: { label: '重点区域 解除日', pref: '1月5日予定', moe: '1月6日予定' },
    },
  };
  const rareUnpubCase = {
    ...baseCase,
    key: 'case:03209:2026-12-12:ハシブトガラス:1',
    status: 'pending',
    status_label: '検査中・疑い',
    collection_date: '2026-12-12',
    collection_date_display: '12月12日',
    municipality: '一関市',
    municipality_code: '03209',
    species: 'ハシブトガラス',
    is_rare_species: null,
    rare_species_raw: '',
    source_presence: 'pref',
    moe_raw: null,
    discrepancies: {},
  };
  const negOnlyCase = {
    ...baseCase,
    key: 'case:03202:2026-12-13:カルガモ:1',
    status: 'negative',
    status_label: '陰性・判定不能',
    collection_date: '2026-12-13',
    collection_date_display: '12月13日',
    municipality: '宮古市',
    municipality_code: '03202',
    species: 'カルガモ',
    is_rare_species: false,
    discrepancies: {},
  };
  const dataJs = 'const DATA = ' + JSON.stringify([discCase, rareUnpubCase, negOnlyCase]).replace(/<\//g, '<\\/') + ';';
  const fixtureHtml = html.replace(
    /\/\* DATA_START \*\/[\s\S]*?\/\* DATA_END \*\//,
    `/* DATA_START */\n${dataJs}\n/* DATA_END */`
  );
  const tmpFile = path.join(os.tmpdir(), `iwate-disc-fixture-${Date.now()}.html`);
  fs.writeFileSync(tmpFile, fixtureHtml, 'utf8');
  return tmpFile;
}

// Build a synthetic fixture with an environmental water sample (Takizawa) + wildbird (Morioka) for REVIEW7 W
function buildEnvWaterFixture() {
  const baseCase = jsonData.cases[0];
  const birdCase = {
    ...baseCase,
    is_non_bird_sample: false,
  };
  const envWaterCase = {
    ...baseCase,
    key: 'moe:66',
    status: 'confirmed',
    status_label: '高病原性確定',
    collection_date: '2026-11-02',
    collection_date_display: '11月2日',
    municipality: '滝沢市',
    municipality_code: '03216',
    species: '該当なし（環境試料(水)）',
    sample_type: '環境試料(水)',
    is_non_bird_sample: true,
    is_rare_species: false,
    rare_species_raw: 'ー',
    positive_count: 1,
    positive_count_raw: '6検体（うち1検体で検出）',
    moe_case_no: 66,
    moe_case_no_raw: '66例目',
    moe_pref_case_no: 1,
    moe_pref_case_no_raw: '1例目',
    pref_no: '',
    pref_listed: false,
    pref_removed: false,
    source_presence: 'moe',
    pref_raw: null,
    final_result: 'H5亜型高病原性（NA亜型確定不可）',
    discrepancies: {},
  };
  const dataJs = 'const DATA = ' + JSON.stringify([envWaterCase, birdCase]).replace(/<\//g, '<\\/') + ';';
  const fixtureHtml = html.replace(
    /\/\* DATA_START \*\/[\s\S]*?\/\* DATA_END \*\//,
    `/* DATA_START */\n${dataJs}\n/* DATA_END */`
  );
  const tmpFile = path.join(os.tmpdir(), `iwate-envwater-fixture-${Date.now()}.html`);
  fs.writeFileSync(tmpFile, fixtureHtml, 'utf8');
  return tmpFile;
}

// Build a synthetic fixture for missing_from_source (unconfirmed all / partial pref) and removal_confirmed (Principles 2 & 3)
function buildMissingStatusFixture() {
  const baseCase = jsonData.cases[0];
  const missingAllCase = {
    ...baseCase,
    key: 'moe:60',
    status: 'confirmed',
    status_label: '高病原性確定',
    moe_case_no: 60,
    moe_case_no_raw: '60例目',
    moe_pref_case_no: 1,
    moe_pref_case_no_raw: '1例目',
    pref_no: '1',
    pref_listed: false,
    pref_removed: false,
    missing_from_source: true,
    missing_sources: ['pref', 'moe'],
    missing_scope: 'all',
    removal_confirmed: '',
    discrepancies: {},
  };
  const missingPrefCase = {
    ...baseCase,
    key: 'moe:61',
    status: 'confirmed',
    status_label: '高病原性確定',
    municipality: '滝沢市',
    municipality_code: '03216',
    species: 'ハシブトガラス',
    moe_case_no: 61,
    moe_case_no_raw: '61例目',
    moe_pref_case_no: 2,
    moe_pref_case_no_raw: '2例目',
    pref_no: '2',
    pref_listed: false,
    pref_removed: false,
    missing_from_source: true,
    missing_sources: ['pref'],
    missing_scope: 'pref',
    removal_confirmed: '',
    discrepancies: {},
  };
  const confirmedRemovedCase = {
    ...baseCase,
    key: 'pref:3',
    status: 'pending',
    status_label: '検査中・疑い',
    municipality: '一関市',
    municipality_code: '03209',
    species: 'マガモ',
    moe_case_no: null,
    moe_case_no_raw: '',
    moe_pref_case_no: null,
    moe_pref_case_no_raw: '',
    pref_no: '3',
    pref_listed: false,
    pref_removed: true,
    missing_from_source: true,
    missing_sources: ['pref'],
    missing_scope: 'all',
    removal_confirmed: '陰性のため県表から削除（2026-12-15 確認）',
    removal_confirmed_by_source: { pref: '陰性のため県表から削除（2026-12-15 確認）', moe: '' },
    discrepancies: {},
  };
  const dataJs = 'const DATA = ' + JSON.stringify([missingAllCase, missingPrefCase, confirmedRemovedCase]).replace(/<\//g, '<\\/') + ';';
  const fixtureHtml = html.replace(
    /\/\* DATA_START \*\/[\s\S]*?\/\* DATA_END \*\//,
    `/* DATA_START */\n${dataJs}\n/* DATA_END */`
  );
  const tmpFile = path.join(os.tmpdir(), `iwate-missing-fixture-${Date.now()}.html`);
  fs.writeFileSync(tmpFile, fixtureHtml, 'utf8');
  return tmpFile;
}

function buildReview9AbAcFixture() {
  const baseCase = jsonData.cases[0];
  const abPartialConfirmed = {
    ...baseCase,
    key: 'moe:70',
    status: 'confirmed',
    status_label: '高病原性確定',
    municipality: '盛岡市',
    municipality_code: '03201',
    species: 'オオハクチョウ',
    moe_case_no: 70,
    moe_case_no_raw: '70例目',
    moe_pref_case_no: 1,
    moe_pref_case_no_raw: '1例目',
    pref_no: '1',
    pref_listed: false,
    pref_removed: true,
    missing_from_source: true,
    missing_sources: ['pref', 'moe'],
    missing_scope: 'all',
    removal_confirmed: '',
    removal_confirmed_by_source: {
      pref: '県表からの削除を確認（12/15）',
      moe: '',
    },
    pref_last_seen_label: '令和8年12月14日更新',
    moe_last_seen_label: '12月11日現在',
    discrepancies: {},
  };
  const acPrefMissing = {
    ...baseCase,
    key: 'moe:71',
    status: 'confirmed',
    status_label: '高病原性確定',
    municipality: '滝沢市',
    municipality_code: '03216',
    species: 'ハシブトガラス',
    moe_case_no: 71,
    moe_case_no_raw: '71例目',
    moe_pref_case_no: 2,
    moe_pref_case_no_raw: '2例目',
    pref_no: '2',
    pref_listed: false,
    pref_removed: false,
    missing_from_source: true,
    missing_sources: ['pref'],
    missing_scope: 'pref',
    removal_confirmed: '',
    removal_confirmed_by_source: { pref: '', moe: '' },
    pref_last_seen_label: '令和8年12月14日更新',
    moe_last_seen_label: '12月15日現在',
    pref_raw: {
      ...(baseCase.pref_raw || {}),
      pref_no: '2',
      rapid_test_result: '陽性',
      gene_test_result: 'H5亜型陽性',
      pathogenicity_result: '高病原性',
    },
    discrepancies: {},
  };
  const acMoeMissing = {
    ...baseCase,
    key: 'moe:72',
    status: 'confirmed',
    status_label: '高病原性確定',
    municipality: '一関市',
    municipality_code: '03209',
    species: 'マガモ',
    moe_case_no: 72,
    moe_case_no_raw: '72例目',
    moe_pref_case_no: 3,
    moe_pref_case_no_raw: '3例目',
    pref_no: '3',
    pref_listed: true,
    pref_removed: false,
    missing_from_source: true,
    missing_sources: ['moe'],
    missing_scope: 'moe',
    removal_confirmed: '',
    removal_confirmed_by_source: { pref: '', moe: '' },
    pref_last_seen_label: '令和8年12月15日更新',
    moe_last_seen_label: '12月11日現在',
    zone_designated: '2026-12-10',
    zone_designated_display: '12/10',
    zone_lifted_display: '1/6予定',
    pref_raw: {
      ...(baseCase.pref_raw || {}),
      pref_no: '3',
      zone_designated: '',
      zone_designated_raw: '',
      zone_designated_display: '',
      zone_lifted_raw: '',
      zone_lifted_display: '',
    },
    moe_raw: {
      ...(baseCase.moe_raw || {}),
      zone_designated: '2026-12-10',
      zone_designated_raw: '12/10',
      zone_designated_display: '12/10',
      zone_lifted_raw: '1/6予定',
      zone_lifted_display: '1/6予定',
    },
    source_urls: {
      pref: (baseCase.source_urls && baseCase.source_urls.pref) || 'https://www.pref.iwate.jp/kurashikankyou/shizen/yasei/1049896/1102666.html',
      moe_index: (baseCase.source_urls && baseCase.source_urls.moe_index) || 'https://www.env.go.jp/nature/dobutsu/bird_flu/',
      moe_pdf: 'https://www.env.go.jp/content/old_0001.pdf',
    },
    discrepancies: {},
  };
  const nextMeta = {
    ...jsonData.meta,
    moe_pdf_url: 'https://www.env.go.jp/content/new_0002.pdf',
    moe_as_of_label: '12月15日現在',
    warnings: [
      '要確認: 前回まで環境省公表されていた事例（国内70例目・県内1例目 / 盛岡市 2026-12-09 オオハクチョウ）が今回の環境省資料に見当たりません。前回の環境省公表値を保持しています。',
    ],
  };
  const dataJs = 'const DATA = ' + JSON.stringify([abPartialConfirmed, acPrefMissing, acMoeMissing]).replace(/<\//g, '<\\/') + ';';
  const metaJs = 'const META = ' + JSON.stringify(nextMeta).replace(/<\//g, '<\\/') + ';';
  const fixtureHtml = html
    .replace(/\/\* DATA_START \*\/[\s\S]*?\/\* DATA_END \*\//, `/* DATA_START */\n${dataJs}\n/* DATA_END */`)
    .replace(/\/\* META_START \*\/[\s\S]*?\/\* META_END \*\//, `/* META_START */\n${metaJs}\n/* META_END */`);
  const tmpFile = path.join(os.tmpdir(), `iwate-review9-abac-fixture-${Date.now()}.html`);
  fs.writeFileSync(tmpFile, fixtureHtml, 'utf8');
  return tmpFile;
}

const VIEWPORTS = [
  { name: 'pc-1280x800', w: 1280, h: 800, touch: false },
  { name: 'ipad-portrait', w: 820, h: 1180, touch: true },
  { name: 'ipad-landscape', w: 1180, h: 820, touch: true },
  { name: 'iphone-portrait', w: 390, h: 844, touch: true },
  { name: 'iphone-landscape', w: 844, h: 390, touch: true },
  { name: 'iphone-se2-landscape', w: 667, h: 375, touch: true },
  { name: 'iphone-se1-landscape', w: 568, h: 320, touch: true },
  { name: 'mobile-320', w: 320, h: 700, touch: true },
];

(async () => {
  const { chromium } = loadPlaywright();
  const browser = await chromium.launch({ headless: true });
  const multiFixture = buildMultiCaseFixture();
  const discFixture = buildDiscrepancyFixture();
  const envWaterFixture = buildEnvWaterFixture();
  const missingFixture = buildMissingStatusFixture();
  const review9Fixture = buildReview9AbAcFixture();

  try {
    const targetUrl = pathToFileURL(htmlPath).href;
    for (const vp of VIEWPORTS) {
      const ctx = await browser.newContext({
        viewport: { width: vp.w, height: vp.h },
        hasTouch: vp.touch,
        isMobile: vp.w < 768,
      });
      const page = await ctx.newPage();
      const errors = [];
      page.on('pageerror', e => errors.push('pageerror: ' + e.message));
      page.on('console', m => {
        if (m.type() === 'error') errors.push('console: ' + m.text());
      });

      await page.goto(targetUrl, { waitUntil: 'domcontentloaded' });
      await page.waitForFunction(() => document.querySelectorAll('#map svg path.leaflet-interactive').length === 33);
      await page.waitForTimeout(350);

      const check = await page.evaluate(() => {
        const overflow = document.documentElement.scrollWidth > document.documentElement.clientWidth;
        const mapEl = document.getElementById('map');
        const mapRect = mapEl.getBoundingClientRect();
        const paths = Array.from(document.querySelectorAll('#map svg path.leaflet-interactive'));
        const circles = document.querySelectorAll('#map svg circle').length;

        let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
        for (const p of paths) {
          const r = p.getBoundingClientRect();
          if (r.width === 0 && r.height === 0) continue;
          minX = Math.min(minX, r.left);
          minY = Math.min(minY, r.top);
          maxX = Math.max(maxX, r.right);
          maxY = Math.max(maxY, r.bottom);
        }
        const fitsMap =
          minX >= mapRect.left - 3 &&
          minY >= mapRect.top - 3 &&
          maxX <= mapRect.right + 3 &&
          maxY <= mapRect.bottom + 3;
        const fitsViewport =
          minX >= -1 &&
          minY >= -1 &&
          maxX <= window.innerWidth + 1 &&
          maxY <= window.innerHeight + 1;

        const bodyText = document.body.innerText;
        const hasPrefTs = bodyText.includes('岩手県 令和8年');
        const hasMoeTs = bodyText.includes('環境省 ') && bodyText.includes('現在');
        const hasChecked = bodyText.includes('最終確認:');
        const hasGsi = bodyText.includes('国土地理院');
        const hasN03 = bodyText.includes('国土数値情報') && bodyText.includes('N03-2023');
        const hasNotice =
          bodyText.includes('触らずに') &&
          !bodyText.includes('素手で触らず') &&
          bodyText.includes('広域振興局') &&
          !!document.querySelector('a[href*="1060670"]');
        const hasScopeLabel = bodyText.includes('検出市町村数（確定・検査中）');

        return {
          overflow,
          scrollY: window.scrollY,
          scrollWidth: document.documentElement.scrollWidth,
          clientWidth: document.documentElement.clientWidth,
          polygonCount: paths.length,
          circles,
          fitsMap,
          fitsViewport,
          mapRect: { l: mapRect.left, t: mapRect.top, r: mapRect.right, b: mapRect.bottom },
          polyBox: { minX, minY, maxX, maxY },
          hasPrefTs, hasMoeTs, hasChecked, hasGsi, hasN03, hasNotice, hasScopeLabel,
        };
      });

      assert.equal(check.overflow, false, `${vp.name}: horizontal overflow ${check.scrollWidth} > ${check.clientWidth}`);
      assert.equal(check.scrollY, 0, `${vp.name}: unexpected initial scrollY=${check.scrollY}`);
      assert.equal(check.polygonCount, 33, `${vp.name}: expected 33 polygons, got ${check.polygonCount}`);
      assert.equal(check.circles, 0, `${vp.name}: unexpected <circle> elements on map`);
      assert.equal(check.fitsMap, true, `${vp.name}: Iwate polygons exceed #map ${JSON.stringify(check.polyBox)} vs ${JSON.stringify(check.mapRect)}`);
      assert.equal(check.fitsViewport, true, `${vp.name}: Iwate polygons exceed viewport (${vp.w}x${vp.h}) ${JSON.stringify(check.polyBox)}`);
      assert(check.hasPrefTs && check.hasMoeTs && check.hasChecked, `${vp.name}: missing timestamp pills`);
      assert(check.hasGsi && check.hasN03 && check.hasNotice && check.hasScopeLabel, `${vp.name}: missing attribution, notice wording, or scope label`);

      // Tap/click Morioka badge and verify popup fits inside #map and closes cleanly
      const badge = page.locator('.muni-badge-hit[data-muni-code="03201"]');
      assert.equal(await badge.count(), 1, `${vp.name}: Morioka badge missing`);
      await badge.click();
      await page.waitForTimeout(250);

      const popupCheck = await page.evaluate(() => {
        const mapRect = document.getElementById('map').getBoundingClientRect();
        const wrap = document.querySelector('#map .leaflet-popup .leaflet-popup-content-wrapper');
        const closeBtn = document.querySelector('#map .leaflet-popup .leaflet-popup-close-button');
        if (!wrap || !closeBtn) return { open: false };
        const wr = wrap.getBoundingClientRect();
        const cr = closeBtn.getBoundingClientRect();
        return {
          open: true,
          scrollY: window.scrollY,
          text: wrap.innerText,
          insideMap:
            wr.left >= mapRect.left - 1 &&
            wr.top >= mapRect.top - 1 &&
            wr.right <= mapRect.right + 1 &&
            wr.bottom <= mapRect.bottom + 1,
          insideViewport:
            wr.left >= 0 && wr.top >= 0 && wr.right <= window.innerWidth + 1 && wr.bottom <= window.innerHeight + 1,
          closeSize: { w: cr.width, h: cr.height },
          detailVisible: document.getElementById('detail').style.display === 'block',
        };
      });
      assert.equal(popupCheck.open, true, `${vp.name}: popup did not open`);
      assert.equal(popupCheck.scrollY, 0, `${vp.name}: scrollY jumped to ${popupCheck.scrollY} after popup open`);
      assert(popupCheck.text.includes('盛岡市') && popupCheck.text.includes('オオハクチョウ'), `${vp.name}: popup content mismatch`);
      assert.equal(popupCheck.insideMap, true, `${vp.name}: popup overflows #map`);
      assert.equal(popupCheck.insideViewport, true, `${vp.name}: popup overflows viewport`);
      assert(popupCheck.closeSize.w >= 44 && popupCheck.closeSize.h >= 44, `${vp.name}: close button < 44px`);
      assert.equal(popupCheck.detailVisible, true, `${vp.name}: detail panel not shown`);

      await page.locator('#map .leaflet-popup .leaflet-popup-close-button').click();
      await page.waitForTimeout(200);
      assert.equal(await page.locator('#map .leaflet-popup').count(), 0, `${vp.name}: popup did not close`);

      assert.deepStrictEqual(errors, [], `${vp.name}: console/page errors: ${errors.join('; ')}`);
      console.log(`[PASS] Chromium ${vp.name} (${vp.w}x${vp.h}): 33 polygons fit, popup opens/closes cleanly, 0 errors`);
      await ctx.close();
    }

    // Multi-case candidate popup test (.leaflet-popup.pick)
    const multiCtx = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
    const multiPage = await multiCtx.newPage();
    const multiErrors = [];
    multiPage.on('pageerror', e => multiErrors.push(e.message));
    multiPage.on('console', m => { if (m.type() === 'error') multiErrors.push(m.text()); });

    await multiPage.goto(pathToFileURL(multiFixture).href, { waitUntil: 'domcontentloaded' });
    await multiPage.waitForFunction(() => document.querySelector('.muni-badge-hit[data-muni-code="03201"]') !== null);
    await multiPage.waitForTimeout(300);

    await multiPage.locator('.muni-badge-hit[data-muni-code="03201"]').click();
    await multiPage.waitForTimeout(250);
    const pickBtns = multiPage.locator('#map .leaflet-popup.pick button[data-pick-key]');
    assert.equal(await pickBtns.count(), 2, 'Multi-case pick popup must list 2 candidates');
    const btnBox = await pickBtns.nth(1).boundingBox();
    assert(btnBox && btnBox.height >= 44, 'Candidate button must be >= 44px tall');

    await pickBtns.nth(1).click();
    await multiPage.waitForTimeout(250);
    const pickedText = await multiPage.locator('#map .leaflet-popup:not(.pick)').innerText();
    assert(pickedText.includes('ハシブトガラス') && pickedText.includes('高病原性確定'), 'Selected 2nd case popup mismatch');
    await multiPage.locator('#map .leaflet-popup .leaflet-popup-close-button').click();
    await multiPage.waitForTimeout(200);
    assert.equal(await multiPage.locator('#map .leaflet-popup').count(), 0, 'Picked case popup did not close');
    assert.deepStrictEqual(multiErrors, [], `Multi-case errors: ${multiErrors.join('; ')}`);
    console.log('[PASS] Chromium multi-case fixture: .leaflet-popup.pick opens, selects 2nd case, closes cleanly');
    await multiCtx.close();

    // Discrepancy + unpublished rare species + negative-only municipality DOM rendering test
    const discCtx = await browser.newContext({ viewport: { width: 1280, height: 800 }, hasTouch: false });
    const discPage = await discCtx.newPage();
    const discErrors = [];
    discPage.on('pageerror', e => discErrors.push(e.message));
    discPage.on('console', m => { if (m.type() === 'error') discErrors.push(m.text()); });

    await discPage.goto(pathToFileURL(discFixture).href, { waitUntil: 'domcontentloaded' });
    await discPage.waitForFunction(() => document.querySelectorAll('#map svg path.leaflet-interactive').length === 33);
    await discPage.waitForTimeout(300);

    const summaryText = await discPage.locator('#summary').innerText();
    assert(summaryText.includes('2 / 33'), `Expected 2 / 33 detected munis, got: ${summaryText}`);
    assert(summaryText.includes('検出市町村数（確定・検査中）'), `Missing scope label in summary: ${summaryText}`);
    assert(summaryText.includes('陰性のみ 1市町村'), `Missing negative-only note in summary: ${summaryText}`);

    const tableText = await discPage.locator('#table').innerText();
    assert(tableText.includes('県公表: 滝沢市') && tableText.includes('環境省公表: 盛岡市'), `Table missing municipality discrepancy: ${tableText}`);

    await discPage.locator('.muni-badge-hit[data-muni-code="03201"]').click();
    await discPage.waitForTimeout(250);
    const discPopupText = await discPage.locator('#map .leaflet-popup .leaflet-popup-content-wrapper').innerText();
    const discDetailText = await discPage.locator('#detail').innerText();
    for (const [label, txt] of [['popup', discPopupText], ['detail', discDetailText]]) {
      assert(txt.includes('県公表') && txt.includes('環境省公表'), `${label} missing source labels`);
      assert(txt.includes('滝沢市') && txt.includes('盛岡市'), `${label} missing municipality discrepancy values`);
      assert(txt.includes('2羽') && txt.includes('1羽'), `${label} missing positive_count discrepancy values`);
      assert(txt.includes('1月5日予定') && txt.includes('1月6日予定'), `${label} missing zone_lifted discrepancy values`);
    }

    // Click Ichinoseki row (is_rare_species: null -> 未公表, not 非該当)
    await discPage.locator('#table tbody tr[data-key="case:03209:2026-12-12:ハシブトガラス:1"]').click();
    await discPage.waitForTimeout(250);
    const unpubPopupText = await discPage.locator('#map .leaflet-popup .leaflet-popup-content-wrapper').innerText();
    const unpubDetailText = await discPage.locator('#detail').innerText();
    assert(unpubPopupText.includes('希少種: 未公表') && !unpubPopupText.includes('希少種: 非該当'), `Popup rare species mismatch: ${unpubPopupText}`);
    assert(unpubDetailText.includes('国内希少種') && unpubDetailText.includes('未公表') && !unpubDetailText.includes('非該当'), `Detail rare species mismatch: ${unpubDetailText}`);

    assert.deepStrictEqual(discErrors, [], `Discrepancy fixture errors: ${discErrors.join('; ')}`);
    console.log('[PASS] Chromium discrepancy/rare-species/summary fixture: DOM renders 県公表/環境省公表, 未公表, and 陰性のみ 1市町村');
    await discCtx.close();

    // REVIEW7 W: Environmental water sample count label & raw value (no '羽' / '陽性羽数') vs wildbird ('陽性羽数' / '1羽')
    const envCtx = await browser.newContext({ viewport: { width: 1280, height: 800 }, hasTouch: false });
    const envPage = await envCtx.newPage();
    const envErrors = [];
    envPage.on('pageerror', e => envErrors.push(e.message));
    envPage.on('console', m => { if (m.type() === 'error') envErrors.push(m.text()); });

    await envPage.goto(pathToFileURL(envWaterFixture).href, { waitUntil: 'domcontentloaded' });
    await envPage.waitForFunction(() => document.querySelectorAll('#map svg path.leaflet-interactive').length === 33);
    await envPage.waitForTimeout(300);

    const takizawaRowText = await envPage.locator('#table tbody tr[data-key="moe:66"]').innerText();
    assert(takizawaRowText.includes('検体数・検出数'), `W Chromium table missing '検体数・検出数': ${takizawaRowText}`);
    assert(takizawaRowText.includes('6検体（うち1検体で検出）'), `W Chromium table missing raw count: ${takizawaRowText}`);
    assert(!takizawaRowText.includes('1羽') && !takizawaRowText.includes('陽性羽数'), `W Chromium table leaked bird unit: ${takizawaRowText}`);

    const moriokaRowText = await envPage.locator(`#table tbody tr[data-key="${jsonData.cases[0].key}"]`).innerText();
    assert(moriokaRowText.includes('陽性羽数') && moriokaRowText.includes('1羽'), `W Chromium Morioka row mismatch: ${moriokaRowText}`);

    await envPage.locator('#table tbody tr[data-key="moe:66"]').click();
    await envPage.waitForTimeout(250);
    const envPopupText = await envPage.locator('#map .leaflet-popup .leaflet-popup-content-wrapper').innerText();
    const envDetailText = await envPage.locator('#detail').innerText();
    for (const [label, txt] of [['popup', envPopupText], ['detail', envDetailText]]) {
      assert(txt.includes('検体数・検出数'), `W Chromium ${label} missing '検体数・検出数': ${txt}`);
      assert(txt.includes('6検体（うち1検体で検出）'), `W Chromium ${label} missing raw count: ${txt}`);
      assert(!txt.includes('1羽') && !txt.includes('陽性羽数'), `W Chromium ${label} leaked bird unit: ${txt}`);
    }

    await envPage.locator(`#table tbody tr[data-key="${jsonData.cases[0].key}"]`).click();
    await envPage.waitForTimeout(250);
    const birdPopupText = await envPage.locator('#map .leaflet-popup .leaflet-popup-content-wrapper').innerText();
    const birdDetailText = await envPage.locator('#detail').innerText();
    for (const [label, txt] of [['popup', birdPopupText], ['detail', birdDetailText]]) {
      assert(txt.includes('陽性羽数') && txt.includes('1羽'), `W Chromium Morioka ${label} missing bird unit: ${txt}`);
    }

    assert.deepStrictEqual(envErrors, [], `Env water fixture errors: ${envErrors.join('; ')}`);
    console.log('[PASS] Chromium REVIEW7 W fixture: Takizawa env water shows 検体数・検出数 / 6検体（うち1検体で検出） (no 1羽/陽性羽数); Morioka shows 陽性羽数 / 1羽');
    await envCtx.close();

    // REVIEW8 Principles 2 & 3: Missing-from-source & removal_confirmed DOM rendering test
    const missCtx = await browser.newContext({ viewport: { width: 1280, height: 800 }, hasTouch: false });
    const missPage = await missCtx.newPage();
    const missErrors = [];
    missPage.on('pageerror', e => missErrors.push(e.message));
    missPage.on('console', m => { if (m.type() === 'error') missErrors.push(m.text()); });

    await missPage.goto(pathToFileURL(missingFixture).href, { waitUntil: 'domcontentloaded' });
    await missPage.waitForFunction(() => document.querySelectorAll('#map svg path.leaflet-interactive').length === 33);
    await missPage.waitForTimeout(300);

    for (const [key, expectedLabel, expectedDetail] of [
      ['moe:60', '前回まで公表／今回の資料に見当たらない（要確認）', null],
      ['moe:61', '前回まで県公表／今回の県資料に見当たらない（要確認）', null],
      ['pref:3', '県表から削除済み（確認済み）', '陰性のため県表から削除（2026-12-15 確認）'],
    ]) {
      const rowTxt = await missPage.locator(`#table tbody tr[data-key="${key}"]`).innerText();
      assert(rowTxt.includes(expectedLabel), `Missing fixture table(${key}) missing '${expectedLabel}': ${rowTxt}`);
      if (expectedDetail) assert(rowTxt.includes(expectedDetail), `Missing fixture table(${key}) missing detail: ${rowTxt}`);

      await missPage.locator(`#table tbody tr[data-key="${key}"]`).click();
      await missPage.waitForTimeout(250);
      const popTxt = await missPage.locator('#map .leaflet-popup .leaflet-popup-content-wrapper').innerText();
      const detTxt = await missPage.locator('#detail').innerText();
      for (const [area, txt] of [['popup', popTxt], ['detail', detTxt]]) {
        assert(txt.includes(expectedLabel), `Missing fixture ${area}(${key}) missing '${expectedLabel}': ${txt}`);
        if (expectedDetail) assert(txt.includes(expectedDetail), `Missing fixture ${area}(${key}) missing detail: ${txt}`);
      }
    }

    assert.deepStrictEqual(missErrors, [], `Missing status fixture errors: ${missErrors.join('; ')}`);
    console.log('[PASS] Chromium REVIEW8 fixture: missing_from_source (all & pref) and removal_confirmed render in table, popup, and detail');
    await missCtx.close();

    // REVIEW9 AB & AC: Per-source removal_confirmed + preserved pref_raw / as_of / historical PDF URL
    const r9Ctx = await browser.newContext({ viewport: { width: 1280, height: 800 }, hasTouch: false });
    const r9Page = await r9Ctx.newPage();
    const r9Errors = [];
    r9Page.on('pageerror', e => r9Errors.push(e.message));
    r9Page.on('console', m => { if (m.type() === 'error') r9Errors.push(m.text()); });

    await r9Page.goto(pathToFileURL(review9Fixture).href, { waitUntil: 'domcontentloaded' });
    await r9Page.waitForFunction(() => document.querySelectorAll('#map svg path.leaflet-interactive').length === 33);
    await r9Page.waitForTimeout(300);

    // AB: Pref confirmed + MOE unconfirmed missing -> source-specific label AND visible warnings-box
    const abLabel = '県表から削除済み（確認済み）／環境省の資料に見当たらない（要確認）';
    const abRowTxt = await r9Page.locator('#table tbody tr[data-key="moe:70"]').innerText();
    assert(abRowTxt.includes(abLabel), `AB Chromium table missing '${abLabel}': ${abRowTxt}`);
    const warnDisplay = await r9Page.locator('#warnings-box').evaluate(el => getComputedStyle(el).display);
    const warnTxt = await r9Page.locator('#warnings-box').innerText();
    assert.notEqual(warnDisplay, 'none', 'AB Chromium #warnings-box should be visible');
    assert(warnTxt.includes('要確認') && warnTxt.includes('国内70例目'), `AB Chromium warnings-box mismatch: ${warnTxt}`);

    await r9Page.locator('#table tbody tr[data-key="moe:70"]').click();
    await r9Page.waitForTimeout(250);
    const abPopTxt = await r9Page.locator('#map .leaflet-popup .leaflet-popup-content-wrapper').innerText();
    const abDetTxt = await r9Page.locator('#detail').innerText();
    for (const [area, txt] of [['popup', abPopTxt], ['detail', abDetTxt]]) {
      assert(txt.includes(abLabel), `AB Chromium ${area} missing '${abLabel}': ${txt}`);
      assert(txt.includes('県表からの削除を確認（12/15）'), `AB Chromium ${area} missing pref confirm memo: ${txt}`);
    }

    // AC (Pref missing): Detail shows preserved gene_test_result 'H5亜型陽性' and '令和8年12月14日更新の県資料による'
    await r9Page.locator('#table tbody tr[data-key="moe:71"]').click();
    await r9Page.waitForTimeout(250);
    const ac1DetTxt = await r9Page.locator('#detail').innerText();
    assert(ac1DetTxt.includes('H5亜型陽性'), `AC Chromium pref-missing detail missing H5亜型陽性: ${ac1DetTxt}`);
    assert(ac1DetTxt.includes('令和8年12月14日更新の県資料による'), `AC Chromium pref-missing detail missing pref as_of: ${ac1DetTxt}`);

    // AC & AK (MOE missing): Detail & popup show '12月11日現在の環境省PDFによる', preserved zone_designated '12/10' (NOT '未設定・未公表'), and historical PDF link
    await r9Page.locator('#table tbody tr[data-key="moe:72"]').click();
    await r9Page.waitForTimeout(250);
    const ac2PopTxt = await r9Page.locator('#map .leaflet-popup .leaflet-popup-content-wrapper').innerText();
    const ac2DetTxt = await r9Page.locator('#detail').innerText();
    assert(ac2DetTxt.includes('12月11日現在の環境省PDFによる'), `AC Chromium moe-missing detail missing moe as_of: ${ac2DetTxt}`);
    for (const [area, txt] of [['popup', ac2PopTxt], ['detail', ac2DetTxt]]) {
      assert(
        txt.includes('指定: 12/10（12月11日現在の環境省PDFによる）'),
        `AK Chromium moe-missing ${area} missing preserved zone_designated with as_of: ${txt}`
      );
      assert(
        !txt.includes('未設定・未公表'),
        `AK Chromium moe-missing ${area} should NOT show 未設定・未公表: ${txt}`
      );
    }
    const pdfHrefs = await r9Page.locator('#detail a[href$=".pdf"]').evaluateAll(els => els.map(a => a.getAttribute('href')));
    assert(pdfHrefs.includes('https://www.env.go.jp/content/old_0001.pdf'), `AC Chromium detail missing historical old_0001.pdf: ${JSON.stringify(pdfHrefs)}`);
    assert(!pdfHrefs.includes('https://www.env.go.jp/content/new_0002.pdf'), `AC Chromium detail leaked latest new_0002.pdf: ${JSON.stringify(pdfHrefs)}`);

    assert.deepStrictEqual(r9Errors, [], `REVIEW9 AB/AC + REVIEW10 AK fixture errors: ${r9Errors.join('; ')}`);
    console.log('[PASS] Chromium REVIEW9 AB/AC + REVIEW10 AK fixture: per-source removal_confirmed + warnings-box + preserved pref_raw/as_of/historical PDF link + preserved zone_designated verified');
    await r9Ctx.close();

    console.log('=== ALL CHROMIUM VERIFICATION CHECKS PASSED ===');
  } finally {
    await browser.close();
    try { fs.unlinkSync(multiFixture); } catch {}
    try { fs.unlinkSync(discFixture); } catch {}
    try { fs.unlinkSync(envWaterFixture); } catch {}
    try { fs.unlinkSync(missingFixture); } catch {}
    try { fs.unlinkSync(review9Fixture); } catch {}
  }
})().catch(err => {
  console.error('FAIL:', err);
  process.exit(1);
});
