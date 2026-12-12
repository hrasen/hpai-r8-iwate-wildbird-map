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

const VIEWPORTS = [
  { name: 'pc-1280x800', w: 1280, h: 800, touch: false },
  { name: 'ipad-portrait', w: 820, h: 1180, touch: true },
  { name: 'ipad-landscape', w: 1180, h: 820, touch: true },
  { name: 'iphone-portrait', w: 390, h: 844, touch: true },
  { name: 'iphone-landscape', w: 844, h: 390, touch: true },
  { name: 'mobile-320', w: 320, h: 700, touch: true },
];

(async () => {
  const { chromium } = loadPlaywright();
  const browser = await chromium.launch({ headless: true });
  const multiFixture = buildMultiCaseFixture();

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

        const bodyText = document.body.innerText;
        const hasPrefTs = bodyText.includes('岩手県 令和8年');
        const hasMoeTs = bodyText.includes('環境省 ') && bodyText.includes('現在');
        const hasChecked = bodyText.includes('最終確認:');
        const hasGsi = bodyText.includes('国土地理院');
        const hasN03 = bodyText.includes('国土数値情報') && bodyText.includes('N03-2023');
        const hasNotice = bodyText.includes('広域振興局') && !!document.querySelector('a[href*="1060670"]');

        return {
          overflow,
          scrollWidth: document.documentElement.scrollWidth,
          clientWidth: document.documentElement.clientWidth,
          polygonCount: paths.length,
          circles,
          fitsMap,
          mapRect: { l: mapRect.left, t: mapRect.top, r: mapRect.right, b: mapRect.bottom },
          polyBox: { minX, minY, maxX, maxY },
          hasPrefTs, hasMoeTs, hasChecked, hasGsi, hasN03, hasNotice,
        };
      });

      assert.equal(check.overflow, false, `${vp.name}: horizontal overflow ${check.scrollWidth} > ${check.clientWidth}`);
      assert.equal(check.polygonCount, 33, `${vp.name}: expected 33 polygons, got ${check.polygonCount}`);
      assert.equal(check.circles, 0, `${vp.name}: unexpected <circle> elements on map`);
      assert.equal(check.fitsMap, true, `${vp.name}: Iwate polygons exceed #map ${JSON.stringify(check.polyBox)} vs ${JSON.stringify(check.mapRect)}`);
      assert(check.hasPrefTs && check.hasMoeTs && check.hasChecked, `${vp.name}: missing timestamp pills`);
      assert(check.hasGsi && check.hasN03 && check.hasNotice, `${vp.name}: missing attribution or notice links`);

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

    console.log('=== ALL CHROMIUM VERIFICATION CHECKS PASSED ===');
  } finally {
    await browser.close();
    try { fs.unlinkSync(multiFixture); } catch {}
  }
})().catch(err => {
  console.error('FAIL:', err);
  process.exit(1);
});
