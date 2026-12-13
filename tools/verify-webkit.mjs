// WebKit real-tap verification across 5 mobile/tablet viewports (single & multi-case).
// Usage: node tools/verify-webkit.mjs
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { createRequire } from 'node:module';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, '..');
const htmlPath = path.join(root, 'index.html');
const jsonPath = path.join(root, 'iwate_r8_wildbird_data.json');

function loadPlaywright() {
  const candidates = [
    process.env.PLAYWRIGHT_CORE_PATH,
    'playwright-core',
    'playwright',
    'C:/Users/hiaki isikawa/AppData/Local/npm-cache/_npx/e41f203b7505f1fb/node_modules/playwright-core',
  ].filter(Boolean);
  const req = createRequire(import.meta.url);
  for (const c of candidates) {
    try {
      return req(c);
    } catch {}
  }
  throw new Error('playwright-core not found');
}

process.env.PLAYWRIGHT_BROWSERS_PATH ||= 'C:/Users/hiaki isikawa/AppData/Local/ms-playwright';
process.env.PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD = '1';

const { webkit } = loadPlaywright();

const CASES = [
  { name: 'iphone-320', w: 320, h: 700, mobile: true },
  { name: 'iphone-390', w: 390, h: 844, mobile: true },
  { name: 'iphone-landscape', w: 844, h: 390, mobile: true },
  { name: 'iphone-se2-landscape', w: 667, h: 375, mobile: true },
  { name: 'iphone-se1-landscape', w: 568, h: 320, mobile: true },
  { name: 'ipad-portrait', w: 820, h: 1180, mobile: true },
  { name: 'ipad-landscape', w: 1180, h: 820, mobile: true },
];

function buildMultiCaseFixture() {
  const html = fs.readFileSync(htmlPath, 'utf8');
  const jsonData = JSON.parse(fs.readFileSync(jsonPath, 'utf8'));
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
  const dataJs = 'const DATA = ' + JSON.stringify([baseCase, case2]).replace(/<\//g, '<\\/') + ';';
  const multiHtml = html.replace(
    /\/\* DATA_START \*\/[\s\S]*?\/\* DATA_END \*\//,
    `/* DATA_START */\n${dataJs}\n/* DATA_END */`
  );
  const tmpFile = path.join(os.tmpdir(), `iwate-webkit-multi-${Date.now()}.html`);
  fs.writeFileSync(tmpFile, multiHtml, 'utf8');
  return tmpFile;
}

function buildEnvWaterFixture() {
  const html = fs.readFileSync(htmlPath, 'utf8');
  const jsonData = JSON.parse(fs.readFileSync(jsonPath, 'utf8'));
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
  const envHtml = html.replace(
    /\/\* DATA_START \*\/[\s\S]*?\/\* DATA_END \*\//,
    `/* DATA_START */\n${dataJs}\n/* DATA_END */`
  );
  const tmpFile = path.join(os.tmpdir(), `iwate-webkit-envwater-${Date.now()}.html`);
  fs.writeFileSync(tmpFile, envHtml, 'utf8');
  return { tmpFile, birdKey: birdCase.key };
}

function buildMissingStatusFixture() {
  const html = fs.readFileSync(htmlPath, 'utf8');
  const jsonData = JSON.parse(fs.readFileSync(jsonPath, 'utf8'));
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
  const dataJs = 'const DATA = ' + JSON.stringify([missingAllCase, confirmedRemovedCase]).replace(/<\//g, '<\\/') + ';';
  const missHtml = html.replace(
    /\/\* DATA_START \*\/[\s\S]*?\/\* DATA_END \*\//,
    `/* DATA_START */\n${dataJs}\n/* DATA_END */`
  );
  const tmpFile = path.join(os.tmpdir(), `iwate-webkit-missing-${Date.now()}.html`);
  fs.writeFileSync(tmpFile, missHtml, 'utf8');
  return tmpFile;
}

function buildReview9AbAcFixture() {
  const html = fs.readFileSync(htmlPath, 'utf8');
  const jsonData = JSON.parse(fs.readFileSync(jsonPath, 'utf8'));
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
  const r9Html = html
    .replace(/\/\* DATA_START \*\/[\s\S]*?\/\* DATA_END \*\//, `/* DATA_START */\n${dataJs}\n/* DATA_END */`)
    .replace(/\/\* META_START \*\/[\s\S]*?\/\* META_END \*\//, `/* META_START */\n${metaJs}\n/* META_END */`);
  const tmpFile = path.join(os.tmpdir(), `iwate-webkit-review9-abac-${Date.now()}.html`);
  fs.writeFileSync(tmpFile, r9Html, 'utf8');
  return tmpFile;
}

const browser = await webkit.launch();
const multiFixture = buildMultiCaseFixture();
const envWaterFixture = buildEnvWaterFixture();
const missingFixture = buildMissingStatusFixture();
const review9Fixture = buildReview9AbAcFixture();
let pass = 0;
let fail = 0;

try {
  const targetUrl = pathToFileURL(htmlPath).href;

  for (const c of CASES) {
    const ctx = await browser.newContext({
      viewport: { width: c.w, height: c.h },
      hasTouch: true,
      isMobile: c.mobile,
    });
    const page = await ctx.newPage();
    const problems = [];
    page.on('pageerror', e => problems.push('pageerror: ' + e.message));
    page.on('console', m => { if (m.type() === 'error') problems.push('console: ' + m.text()); });

    await page.goto(targetUrl, { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => document.querySelectorAll('#map svg path.leaflet-interactive').length === 33);
    await page.waitForTimeout(450);

    const layoutCheck = await page.evaluate(() => {
      const overflow = document.documentElement.scrollWidth > document.documentElement.clientWidth;
      const mapRect = document.getElementById('map').getBoundingClientRect();
      const paths = Array.from(document.querySelectorAll('#map svg path.leaflet-interactive'));
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      for (const p of paths) {
        const r = p.getBoundingClientRect();
        if (r.width === 0 && r.height === 0) continue;
        minX = Math.min(minX, r.left);
        minY = Math.min(minY, r.top);
        maxX = Math.max(maxX, r.right);
        maxY = Math.max(maxY, r.bottom);
      }
      return {
        overflow,
        scrollX: window.scrollX,
        scrollY: window.scrollY,
        fitsMap:
          minX >= mapRect.left - 3 &&
          minY >= mapRect.top - 3 &&
          maxX <= mapRect.right + 3 &&
          maxY <= mapRect.bottom + 3,
        fitsViewport:
          minX >= -1 &&
          minY >= -1 &&
          maxX <= window.innerWidth + 1 &&
          maxY <= window.innerHeight + 1,
      };
    });

    if (layoutCheck.overflow) problems.push('横スクロール発生');
    if (layoutCheck.scrollY !== 0) problems.push(`初期scrollY非0 (${layoutCheck.scrollY})`);
    if (!layoutCheck.fitsMap) problems.push('岩手県全体が地図枠に収まっていない');
    if (!layoutCheck.fitsViewport) problems.push('岩手県全体がビューポートに収まっていない');

    const badgeBox = await page.locator('.muni-badge-hit[data-muni-code="03201"]').boundingBox();
    if (!badgeBox) {
      problems.push('盛岡市バッジ未検出');
    } else {
      await page.touchscreen.tap(badgeBox.x + badgeBox.width / 2, badgeBox.y + badgeBox.height / 2);
      await page.waitForTimeout(350);

      const pop = await page.evaluate(() => {
        const mapRect = document.getElementById('map').getBoundingClientRect();
        const wrap = document.querySelector('#map .leaflet-popup .leaflet-popup-content-wrapper');
        if (!wrap) return { open: false };
        const wr = wrap.getBoundingClientRect();
        return {
          open: true,
          text: wrap.innerText,
          insideMap:
            wr.left >= mapRect.left - 1 &&
            wr.top >= mapRect.top - 1 &&
            wr.right <= mapRect.right + 1 &&
            wr.bottom <= mapRect.bottom + 1,
          insideVp:
            wr.left >= 0 && wr.top >= 0 && wr.right <= window.innerWidth + 1 && wr.bottom <= window.innerHeight + 1,
          scrollX: window.scrollX,
          scrollY: window.scrollY,
        };
      });

      if (!pop.open) problems.push('盛岡市タップでポップアップが開かない');
      else {
        if (!pop.text.includes('盛岡市') || !pop.text.includes('オオハクチョウ')) {
          problems.push('ポップアップ内容不正');
        }
        if (!pop.insideMap || !pop.insideVp) problems.push('ポップアップが枠外にはみ出し');
        if (pop.scrollY !== 0) problems.push(`ポップアップ表示後にscrollY変化 (${pop.scrollY})`);
      }

      const closeBox = await page.locator('#map .leaflet-popup .leaflet-popup-close-button').boundingBox();
      if (!closeBox) {
        problems.push('閉じるボタン未検出');
      } else {
        await page.touchscreen.tap(closeBox.x + closeBox.width / 2, closeBox.y + closeBox.height / 2);
        await page.waitForTimeout(250);
        const stillOpen = await page.locator('#map .leaflet-popup').count();
        if (stillOpen !== 0) problems.push('閉じるボタンでポップアップが閉じない');
      }
    }

    if (problems.length) {
      fail++;
      console.error(`FAIL [WebKit] ${c.name} (${c.w}x${c.h}): ${problems.join(' / ')}`);
    } else {
      pass++;
      console.log(`[PASS] WebKit real-tap: ${c.name} (${c.w}x${c.h}) — 33 munis fit, Morioka tap open/close OK, 0 errors`);
    }
    await ctx.close();
  }

  // Multi-case pick popup real-tap test on WebKit (iPhone 320px, 390px, and narrow landscape 568x320)
  for (const c of [CASES[0], CASES[1], CASES[4]]) {
    const ctx = await browser.newContext({
      viewport: { width: c.w, height: c.h },
      hasTouch: true,
      isMobile: true,
    });
    const page = await ctx.newPage();
    const problems = [];
    page.on('pageerror', e => problems.push('pageerror: ' + e.message));
    page.on('console', m => { if (m.type() === 'error') problems.push('console: ' + m.text()); });

    await page.goto(pathToFileURL(multiFixture).href, { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => document.querySelector('.muni-badge-hit[data-muni-code="03201"]') !== null);
    await page.waitForTimeout(400);

    const badgeBox = await page.locator('.muni-badge-hit[data-muni-code="03201"]').boundingBox();
    await page.touchscreen.tap(badgeBox.x + badgeBox.width / 2, badgeBox.y + badgeBox.height / 2);
    await page.waitForTimeout(350);

    const pickCount = await page.locator('#map .leaflet-popup.pick button[data-pick-key]').count();
    if (pickCount !== 2) {
      problems.push(`候補リスト数不正 (${pickCount})`);
    } else {
      const btn2 = await page.locator('#map .leaflet-popup.pick button[data-pick-key]').nth(1).boundingBox();
      await page.touchscreen.tap(btn2.x + btn2.width / 2, btn2.y + btn2.height / 2);
      await page.waitForTimeout(350);
      const txt = await page.locator('#map .leaflet-popup:not(.pick)').innerText().catch(() => '');
      if (!txt.includes('ハシブトガラス')) problems.push('2件目選択後に詳細ポップアップが開かない');
      const closeBox = await page.locator('#map .leaflet-popup .leaflet-popup-close-button').boundingBox();
      if (closeBox) {
        await page.touchscreen.tap(closeBox.x + closeBox.width / 2, closeBox.y + closeBox.height / 2);
        await page.waitForTimeout(250);
      }
      if ((await page.locator('#map .leaflet-popup').count()) !== 0) problems.push('選択後ポップアップが閉じない');
    }

    if (problems.length) {
      fail++;
      console.error(`FAIL [WebKit multi-case] ${c.name}: ${problems.join(' / ')}`);
    } else {
      pass++;
      console.log(`[PASS] WebKit multi-case real-tap: ${c.name} (${c.w}x${c.h}) — pick list & selection OK`);
    }
    await ctx.close();
  }

  // REVIEW7 W: Environmental water sample display verification on WebKit (Takizawa vs Morioka)
  {
    const ctx = await browser.newContext({
      viewport: { width: 390, height: 844 },
      hasTouch: true,
      isMobile: true,
    });
    const page = await ctx.newPage();
    const problems = [];
    page.on('pageerror', e => problems.push('pageerror: ' + e.message));
    page.on('console', m => { if (m.type() === 'error') problems.push('console: ' + m.text()); });

    await page.goto(pathToFileURL(envWaterFixture.tmpFile).href, { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => document.querySelectorAll('#map svg path.leaflet-interactive').length === 33);
    await page.waitForTimeout(400);

    const takizawaRowText = await page.locator('#table tbody tr[data-key="moe:66"]').innerText();
    if (!takizawaRowText.includes('検体数・検出数') || !takizawaRowText.includes('6検体（うち1検体で検出）')) {
      problems.push(`滝沢市一覧行の表示不足: ${takizawaRowText}`);
    }
    if (takizawaRowText.includes('1羽') || takizawaRowText.includes('陽性羽数')) {
      problems.push(`滝沢市一覧行に羽数表記混入: ${takizawaRowText}`);
    }

    const moriokaRowText = await page.locator(`#table tbody tr[data-key="${envWaterFixture.birdKey}"]`).innerText();
    if (!moriokaRowText.includes('陽性羽数') || !moriokaRowText.includes('1羽')) {
      problems.push(`盛岡市一覧行の羽数表記不足: ${moriokaRowText}`);
    }

    await page.locator('#table tbody tr[data-key="moe:66"]').click();
    await page.waitForTimeout(300);
    const envPopupText = await page.locator('#map .leaflet-popup .leaflet-popup-content-wrapper').innerText().catch(() => '');
    const envDetailText = await page.locator('#detail').innerText().catch(() => '');
    for (const [label, txt] of [['ポップアップ', envPopupText], ['詳細欄', envDetailText]]) {
      if (!txt.includes('検体数・検出数') || !txt.includes('6検体（うち1検体で検出）')) {
        problems.push(`滝沢市${label}の表示不足: ${txt}`);
      }
      if (txt.includes('1羽') || txt.includes('陽性羽数')) {
        problems.push(`滝沢市${label}に羽数表記混入: ${txt}`);
      }
    }

    await page.locator(`#table tbody tr[data-key="${envWaterFixture.birdKey}"]`).click();
    await page.waitForTimeout(300);
    const birdPopupText = await page.locator('#map .leaflet-popup .leaflet-popup-content-wrapper').innerText().catch(() => '');
    const birdDetailText = await page.locator('#detail').innerText().catch(() => '');
    for (const [label, txt] of [['ポップアップ', birdPopupText], ['詳細欄', birdDetailText]]) {
      if (!txt.includes('陽性羽数') || !txt.includes('1羽')) {
        problems.push(`盛岡市${label}の羽数表記不足: ${txt}`);
      }
    }

    if (problems.length) {
      fail++;
      console.error(`FAIL [WebKit REVIEW7 W]: ${problems.join(' / ')}`);
    } else {
      pass++;
      console.log('[PASS] WebKit REVIEW7 W: Takizawa env water shows 検体数・検出数 / 6検体（うち1検体で検出） (no 1羽/陽性羽数); Morioka shows 陽性羽数 / 1羽');
    }
    await ctx.close();
  }

  // REVIEW8 Principles 2 & 3: Missing-from-source & removal_confirmed DOM verification on WebKit
  {
    const ctx = await browser.newContext({
      viewport: { width: 390, height: 844 },
      hasTouch: true,
      isMobile: true,
    });
    const page = await ctx.newPage();
    const problems = [];
    page.on('pageerror', e => problems.push('pageerror: ' + e.message));
    page.on('console', m => { if (m.type() === 'error') problems.push('console: ' + m.text()); });

    await page.goto(pathToFileURL(missingFixture).href, { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => document.querySelectorAll('#map svg path.leaflet-interactive').length === 33);
    await page.waitForTimeout(400);

    for (const [key, expectedLabel, expectedDetail] of [
      ['moe:60', '前回まで公表／今回の資料に見当たらない（要確認）', null],
      ['pref:3', '県表から削除済み（確認済み）', '陰性のため県表から削除（2026-12-15 確認）'],
    ]) {
      const rowTxt = await page.locator(`#table tbody tr[data-key="${key}"]`).innerText();
      if (!rowTxt.includes(expectedLabel)) problems.push(`一覧(${key})に'${expectedLabel}'なし`);
      if (expectedDetail && !rowTxt.includes(expectedDetail)) problems.push(`一覧(${key})に確認本文なし`);

      await page.locator(`#table tbody tr[data-key="${key}"]`).click();
      await page.waitForTimeout(300);
      const popTxt = await page.locator('#map .leaflet-popup .leaflet-popup-content-wrapper').innerText().catch(() => '');
      const detTxt = await page.locator('#detail').innerText().catch(() => '');
      for (const [area, txt] of [['ポップアップ', popTxt], ['詳細欄', detTxt]]) {
        if (!txt.includes(expectedLabel)) problems.push(`${area}(${key})に'${expectedLabel}'なし`);
        if (expectedDetail && !txt.includes(expectedDetail)) problems.push(`${area}(${key})に確認本文なし`);
      }
    }

    if (problems.length) {
      fail++;
      console.error(`FAIL [WebKit REVIEW8 missing/confirmed]: ${problems.join(' / ')}`);
    } else {
      pass++;
      console.log('[PASS] WebKit REVIEW8 missing/confirmed: missing_from_source and removal_confirmed render in table, popup, and detail');
    }
    await ctx.close();
  }

  // REVIEW9 AB & AC: Per-source removal_confirmed + preserved pref_raw / as_of / historical PDF URL on WebKit
  {
    const ctx = await browser.newContext({
      viewport: { width: 390, height: 844 },
      hasTouch: true,
      isMobile: true,
    });
    const page = await ctx.newPage();
    const problems = [];
    page.on('pageerror', e => problems.push('pageerror: ' + e.message));
    page.on('console', m => { if (m.type() === 'error') problems.push('console: ' + m.text()); });

    await page.goto(pathToFileURL(review9Fixture).href, { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => document.querySelectorAll('#map svg path.leaflet-interactive').length === 33);
    await page.waitForTimeout(400);

    const abLabel = '県表から削除済み（確認済み）／環境省の資料に見当たらない（要確認）';
    const abRowTxt = await page.locator('#table tbody tr[data-key="moe:70"]').innerText();
    if (!abRowTxt.includes(abLabel)) problems.push(`AB一覧に'${abLabel}'なし`);
    const warnDisplay = await page.locator('#warnings-box').evaluate(el => getComputedStyle(el).display);
    const warnTxt = await page.locator('#warnings-box').innerText();
    if (warnDisplay === 'none' || !warnTxt.includes('要確認') || !warnTxt.includes('国内70例目')) {
      problems.push(`AB要確認欄の表示不足: display=${warnDisplay}, text=${warnTxt}`);
    }

    await page.locator('#table tbody tr[data-key="moe:70"]').click();
    await page.waitForTimeout(300);
    const abPopTxt = await page.locator('#map .leaflet-popup .leaflet-popup-content-wrapper').innerText().catch(() => '');
    const abDetTxt = await page.locator('#detail').innerText().catch(() => '');
    for (const [area, txt] of [['ポップアップ', abPopTxt], ['詳細欄', abDetTxt]]) {
      if (!txt.includes(abLabel)) problems.push(`AB${area}に'${abLabel}'なし`);
      if (!txt.includes('県表からの削除を確認（12/15）')) problems.push(`AB${area}に県確認メモなし`);
    }

    await page.locator('#table tbody tr[data-key="moe:71"]').click();
    await page.waitForTimeout(300);
    const ac1DetTxt = await page.locator('#detail').innerText().catch(() => '');
    if (!ac1DetTxt.includes('H5亜型陽性')) problems.push(`AC(県欠落)詳細にH5亜型陽性なし`);
    if (!ac1DetTxt.includes('令和8年12月14日更新の県資料による')) problems.push(`AC(県欠落)詳細に県資料時点なし`);

    await page.locator('#table tbody tr[data-key="moe:72"]').click();
    await page.waitForTimeout(300);
    const ac2PopTxt = await page.locator('#map .leaflet-popup .leaflet-popup-content-wrapper').innerText().catch(() => '');
    const ac2DetTxt = await page.locator('#detail').innerText().catch(() => '');
    if (!ac2DetTxt.includes('12月11日現在の環境省PDFによる')) problems.push(`AC(環境省欠落)詳細に環境省PDF時点なし`);
    for (const [area, txt] of [['ポップアップ', ac2PopTxt], ['詳細欄', ac2DetTxt]]) {
      if (!txt.includes('指定: 12/10（12月11日現在の環境省PDFによる）')) {
        problems.push(`AK(環境省欠落)${area}に前回指定日(12/10・時点付き)なし: ${txt}`);
      }
      if (txt.includes('未設定・未公表')) {
        problems.push(`AK(環境省欠落)${area}に「未設定・未公表」が残存`);
      }
    }
    const pdfHrefs = await page.locator('#detail a[href$=".pdf"]').evaluateAll(els => els.map(a => a.getAttribute('href')));
    if (!pdfHrefs.includes('https://www.env.go.jp/content/old_0001.pdf')) problems.push(`AC(環境省欠落)詳細に旧PDFリンクなし: ${JSON.stringify(pdfHrefs)}`);
    if (pdfHrefs.includes('https://www.env.go.jp/content/new_0002.pdf')) problems.push(`AC(環境省欠落)詳細に最新PDFリンク混入: ${JSON.stringify(pdfHrefs)}`);

    if (problems.length) {
      fail++;
      console.error(`FAIL [WebKit REVIEW9 AB/AC + REVIEW10 AK]: ${problems.join(' / ')}`);
    } else {
      pass++;
      console.log('[PASS] WebKit REVIEW9 AB/AC + REVIEW10 AK: per-source removal_confirmed + warnings-box + preserved pref_raw/as_of/historical PDF link + preserved zone_designated verified');
    }
    await ctx.close();
  }
} finally {
  await browser.close();
  try { fs.unlinkSync(multiFixture); } catch {}
  try { fs.unlinkSync(envWaterFixture.tmpFile); } catch {}
  try { fs.unlinkSync(missingFixture); } catch {}
  try { fs.unlinkSync(review9Fixture); } catch {}
}

console.log(`[WebKit Summary] ${pass} PASS / ${fail} FAIL`);
if (fail > 0) process.exit(1);
