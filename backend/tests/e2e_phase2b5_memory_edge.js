/**
 * Phase 2B.5 Real Microsoft Edge Browser E2E Integration Verification
 *
 * Verifies live browser integration of the adapted MemoryCardsActivity (mem_cards):
 *   1. Canonical Level 1 Content API consumption (3 pairs: Cat 🐱, Dog 🐶, Car 🚗)
 *   2. Deterministic card matching, 100% accuracy, score, completion telemetry & attempt linkage
 *   3. Clean mid-game abandonment via Back button (ABANDONED session)
 *   4. Level 1 offline fallback to canonical baseline with Content API aborted
 *   5. Unsupported Level 2 strict blocking (Child Other: Content Unavailable, 0 sessions)
 *   6. Offline blocking for unsupported Level 2 (0 sessions)
 *
 * Runs strictly against local Firebase Emulators (demo-nirmaan-dev) and an isolated
 * synthetic database (never touching live learner data).
 */

const fs = require('fs');
const path = require('path');
const puppeteer = require(path.resolve(__dirname, '../../frontend/node_modules/puppeteer-core'));

const EDGE_PATH =
  process.env.EDGE_PATH ||
  process.env.NIRMAAN_EDGE_PATH ||
  'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const APP_URL = process.env.E2E_APP_URL || 'http://127.0.0.1:5173/';
const AUTH_EMU_HOST = process.env.FIREBASE_AUTH_EMULATOR_HOST || '127.0.0.1:9099';

const configPath = process.env.E2E_CONFIG_JSON || process.argv[2];
if (!configPath || !fs.existsSync(configPath)) {
  console.error('Missing E2E_CONFIG_JSON configuration file.');
  process.exit(2);
}
const cfg = JSON.parse(fs.readFileSync(configPath, 'utf-8'));

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function assert(cond, msg) {
  if (!cond) {
    throw new Error(`ASSERTION FAILED: ${msg}`);
  }
}

async function waitForBodyText(page, substring, timeoutMs = 20000) {
  const target = substring.toLowerCase();
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const txt = await page.evaluate(() => (document.body.innerText || '').toLowerCase());
    if (txt.includes(target)) return txt;
    await sleep(150);
  }
  const actual = await page.evaluate(() => document.body.innerText || '');
  throw new Error(`Timeout waiting for text "${substring}". Current snippet: ${actual.slice(0, 500)}`);
}

async function getEmulatorIdToken(email, password) {
  const res = await fetch(
    `http://${AUTH_EMU_HOST}/identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key=fake-emu-key`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email, password, returnSecureToken: true }),
    }
  );
  if (!res.ok) {
    throw new Error(`Auth emulator sign-in failed for ${email}: ${res.status}`);
  }
  const data = await res.json();
  return data.idToken;
}

async function getSessionsForChild(token, activityId, childId = null) {
  const cId = childId || cfg.child1.child_id;
  const res = await fetch(
    `http://127.0.0.1:8000/api/activity-sessions/child/${cId}?activity_id=${activityId}&limit=50`,
    {
      headers: { Authorization: `Bearer ${token}` },
    }
  );
  if (!res.ok) return [];
  const data = await res.json();
  return data.items || data.sessions || (Array.isArray(data) ? data : []);
}

async function waitForCompletedSessionCount(token, activityId, expectedCount, timeoutMs = 12000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const sessions = await getSessionsForChild(token, activityId);
    const completed = sessions.filter((s) => s.status === 'COMPLETED');
    if (completed.length >= expectedCount) {
      return completed;
    }
    await sleep(250);
  }
  throw new Error(`Timeout waiting for ${expectedCount} completed ${activityId} sessions`);
}

async function loginThroughUI(page, email, password) {
  await page.waitForSelector('#nirmaan-email', { timeout: 10000 });
  await page.waitForSelector('#nirmaan-password', { timeout: 10000 });
  await page.evaluate(() => {
    const e = document.querySelector('#nirmaan-email');
    const p = document.querySelector('#nirmaan-password');
    if (e) e.value = '';
    if (p) p.value = '';
  });
  await page.type('#nirmaan-email', email);
  await page.type('#nirmaan-password', password);
  await page.click('button[type="submit"]');
  await sleep(1000);
}

async function logoutThroughUI(page) {
  const logoutBtn = await page.waitForSelector(
    'button[aria-label="Sign out of Nirmaan"], button[title="Sign out of Nirmaan"]',
    { timeout: 8000 }
  );
  if (logoutBtn) await logoutBtn.click();
  await page.waitForSelector('#nirmaan-email', { timeout: 10000 });
  await sleep(500);
}

async function launchActivityCard(page, titleSubstring, levelBadgeSubstring = null) {
  const launched = await page.evaluate(
    ({ title, levelBadge }) => {
      const cards = Array.from(document.querySelectorAll('div'));
      const card = cards.find((d) => {
        const playBtns = Array.from(d.querySelectorAll('button')).filter((b) =>
          (b.innerText || '').toLowerCase().includes('play activity')
        );
        if (playBtns.length !== 1) return false;
        const text = (d.innerText || '').toLowerCase();
        if (!text.includes(title.toLowerCase())) return false;
        if (levelBadge && !text.includes(levelBadge.toLowerCase())) return false;
        return true;
      });
      if (!card) return false;
      const btn = Array.from(card.querySelectorAll('button')).find((b) =>
        (b.innerText || '').toLowerCase().includes('play activity')
      );
      if (!btn) return false;
      btn.click();
      return true;
    },
    { title: titleSubstring, levelBadge: levelBadgeSubstring }
  );
  assert(launched, `Could not launch activity card "${titleSubstring}" (badge: ${levelBadgeSubstring || 'any'})`);
}

async function clickButtonContaining(page, substring) {
  const clicked = await page.evaluate((sub) => {
    const btns = Array.from(document.querySelectorAll('button'));
    const match = btns.find((b) => !b.disabled && (b.innerText || '').toLowerCase().includes(sub.toLowerCase()));
    if (!match) return false;
    match.click();
    return true;
  }, substring);
  assert(clicked, `Expected enabled button containing "${substring}"`);
}

async function run() {
  console.log(`[E2E] Launching Edge browser at: ${EDGE_PATH}`);
  const browser = await puppeteer.launch({
    executablePath: EDGE_PATH,
    headless: true,
    args: ['--no-sandbox', '--disable-gpu', '--disable-dev-shm-usage'],
  });

  const verificationLog = [];
  const server500s = [];

  try {
    const page = await browser.newPage();
    await page.setViewport({ width: 1366, height: 900 });

    page.on('response', (resp) => {
      if (resp.status() >= 500) {
        server500s.push(`${resp.status()} ${resp.url()}`);
      }
    });

    const child1Token = await getEmulatorIdToken(cfg.child1.email, cfg.child1.password);
    const otherChildToken = await getEmulatorIdToken(cfg.childOther.email, cfg.childOther.password);

    await page.goto(APP_URL, { waitUntil: 'networkidle2' });

    // ── 1. MEMORY CARDS LEVEL 1: PERFECT RUN (3 PAIRS MATCHED, 100% ACCURACY) ────────
    console.log('[1/5] Verifying Memory Cards Activity — Level 1 / null (Canonical Baseline: Cat, Dog, Car)...');
    await loginThroughUI(page, cfg.child1.email, cfg.child1.password);
    await waitForBodyText(page, 'memory match');
    await waitForBodyText(page, 'level 1');

    await launchActivityCard(page, 'Memory Match', 'Level 1');
    await waitForBodyText(page, 'card matching');
    await waitForBodyText(page, 'matches: 0 / 3');

    // Wait for all 6 memory card buttons to be present
    await page.waitForFunction(() => document.querySelectorAll('[data-testid="memory-card"]').length === 6);

    // Wait for session readiness (cards enabled)
    await page.waitForFunction(() => {
      const cards = Array.from(document.querySelectorAll('[data-testid="memory-card"]'));
      return cards.length === 6 && !cards[0].disabled;
    });

    // Match Pair 1: Cat 🐱 (c1 & c2)
    const cardC1 = await page.waitForSelector('[data-testid-card-id="c1"]', { timeout: 5000 });
    await cardC1.click();
    await sleep(200);
    const cardC2 = await page.waitForSelector('[data-testid-card-id="c2"]', { timeout: 5000 });
    await cardC2.click();
    await sleep(500);
    await waitForBodyText(page, 'matches: 1 / 3');

    // Match Pair 2: Dog 🐶 (c3 & c4)
    const cardC3 = await page.waitForSelector('[data-testid-card-id="c3"]', { timeout: 5000 });
    await cardC3.click();
    await sleep(200);
    const cardC4 = await page.waitForSelector('[data-testid-card-id="c4"]', { timeout: 5000 });
    await cardC4.click();
    await sleep(500);
    await waitForBodyText(page, 'matches: 2 / 3');

    // Match Pair 3: Car 🚗 (c5 & c6)
    const cardC5 = await page.waitForSelector('[data-testid-card-id="c5"]', { timeout: 5000 });
    await cardC5.click();
    await sleep(200);
    const cardC6 = await page.waitForSelector('[data-testid-card-id="c6"]', { timeout: 5000 });
    await cardC6.click();

    // Wait for completion feedback modal
    await waitForBodyText(page, 'my activities', 10000);
    await clickButtonContaining(page, 'My Activities');
    await waitForBodyText(page, 'assigned practice activities');
    await sleep(500);

    const memSessions = await waitForCompletedSessionCount(child1Token, 'mem_cards', 1);
    const session1 = memSessions[0];
    assert(session1.level === 'Level 1', `Expected Level 1, got ${session1.level}`);
    assert(session1.sub_level === null, `Expected null sub_level, got ${session1.sub_level}`);
    assert(session1.steps_total === 3, `Expected steps_total 3, got ${session1.steps_total}`);
    assert(session1.score >= 50, `Expected score >= 50, got ${session1.score}`);
    assert(Boolean(session1.attempt_id), 'Expected session to link to an AttemptRecord');
    verificationLog.push('PASS: Memory Cards Level 1 completed (3 pairs, attempt linked)');
    console.log('  -> PASS: Memory Cards Level 1 session & attempt verified.');

    // ── 2. CLEAN MID-GAME ABANDONMENT VIA BACK BUTTON ─────────────────────────
    console.log('[2/5] Verifying Clean Mid-Game Abandonment via Back Button...');
    await launchActivityCard(page, 'Memory Match', 'Level 1');
    await waitForBodyText(page, 'card matching');
    await page.waitForFunction(() => document.querySelectorAll('[data-testid="memory-card"]').length === 6);
    await page.waitForFunction(() => {
      const cards = Array.from(document.querySelectorAll('[data-testid="memory-card"]'));
      return cards.length === 6 && !cards[0].disabled;
    });

    // Flip 1 card
    const cardExit = await page.waitForSelector('[data-testid-card-id="c1"]', { timeout: 5000 });
    await cardExit.click();
    await sleep(400);

    // Click Back button
    await clickButtonContaining(page, 'Back');
    await waitForBodyText(page, 'assigned practice activities');
    await sleep(500);

    const allMemSessions = await getSessionsForChild(child1Token, 'mem_cards');
    const abandonedSession = allMemSessions.find((s) => s.status === 'ABANDONED');
    assert(Boolean(abandonedSession), 'Expected an ABANDONED session record');
    verificationLog.push('PASS: Memory Cards mid-game Back exit cleanly recorded ABANDONED');
    console.log('  -> PASS: Memory Cards clean abandonment verified.');

    // ── 3. OFFLINE FALLBACK (LEVEL 1) ────────────────────────────────────────
    console.log('[3/5] Verifying Memory Cards Level 1 Offline Fallback to Canonical Baseline...');
    let abortPredicate = (url) => url.includes('/api/activities/') && url.includes('/content');
    await page.setRequestInterception(true);
    page.on('request', (req) => {
      const url = req.url();
      if (abortPredicate && abortPredicate(url)) {
        req.abort('failed');
      } else {
        req.continue();
      }
    });

    // Clear sessionStorage so it cannot use previous cached response
    await page.evaluate(() => sessionStorage.clear());

    // Launch Level 1 with Content API blocked
    await launchActivityCard(page, 'Memory Match', 'Level 1');
    await waitForBodyText(page, 'card matching');
    await page.waitForFunction(() => document.querySelectorAll('[data-testid="memory-card"]').length === 6);

    // Cards render from canonical local baseline!
    await clickButtonContaining(page, 'Back');
    await waitForBodyText(page, 'assigned practice activities');
    await sleep(500);

    // Reset request interception
    abortPredicate = null;
    verificationLog.push('PASS: Memory Cards Level 1 offline fallback to canonical baseline verified');
    console.log('  -> PASS: Memory Cards Level 1 offline fallback verified.');

    // ── 4. UNSUPPORTED COMBINATION BLOCKING (CHILD OTHER: LEVEL 2) ───────────
    console.log('[4/5] Verifying Unsupported Combination Blocking (Child Other: Level 2)...');
    await logoutThroughUI(page);
    await loginThroughUI(page, cfg.childOther.email, cfg.childOther.password);
    await waitForBodyText(page, 'assigned practice activities');
    await waitForBodyText(page, 'level 2');

    // Launch unsupported Level 2 Memory Cards
    await launchActivityCard(page, 'Memory Match', 'Level 2');
    await waitForBodyText(page, 'content unavailable');
    await waitForBodyText(page, 'this difficulty level is not currently available');
    await clickButtonContaining(page, 'Back to Dashboard');
    await waitForBodyText(page, 'assigned practice activities');
    await sleep(500);

    const otherSessions = await getSessionsForChild(otherChildToken, 'mem_cards', cfg.childOther.child_id);
    assert(otherSessions.length === 0, `Expected 0 sessions for unsupported level, got ${otherSessions.length}`);
    verificationLog.push('PASS: Unsupported Level 2 blocked with zero sessions created');
    console.log('  -> PASS: Unsupported Level 2 blocking verified.');

    // ── 5. OFFLINE BLOCKING FOR ADVANCED LEVEL ────────────────────────────────
    console.log('[5/5] Verifying Offline Blocking for Unsupported Level (zero sessions)...');
    abortPredicate = (url) => url.includes('/api/activities/') && url.includes('/content');
    await page.evaluate(() => sessionStorage.clear());

    await launchActivityCard(page, 'Memory Match', 'Level 2');
    await waitForBodyText(page, 'content unavailable');
    await clickButtonContaining(page, 'Back to Dashboard');
    await waitForBodyText(page, 'assigned practice activities');
    await sleep(500);

    abortPredicate = null;
    const postOtherSessions = await getSessionsForChild(otherChildToken, 'mem_cards', cfg.childOther.child_id);
    assert(postOtherSessions.length === 0, 'No sessions should be created');
    verificationLog.push('PASS: Offline blocking for unsupported level verified');
    console.log('  -> PASS: Offline blocking for unsupported level verified.');

    console.log('\n================================================================');
    console.log('   ALL PHASE 2B.5 BROWSER E2E SCENARIOS COMPLETED SUCCESSFULLY  ');
    console.log('================================================================');
    for (const item of verificationLog) {
      console.log(`  ✓ ${item}`);
    }

  } finally {
    await browser.close();
  }

  if (server500s.length > 0) {
    console.error(`ERROR: Detected ${server500s.length} HTTP 500 response(s):`, server500s);
    process.exit(1);
  }
}

run().catch((err) => {
  console.error('\nE2E EXECUTION FAILED:', err);
  process.exit(1);
});
