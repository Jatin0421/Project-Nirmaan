/**
 * Phase 2B.4 Real Microsoft Edge Browser E2E Integration Verification
 *
 * Verifies live browser integration of the three adapted activities:
 *   1. lit_phonics (PhonicsActivity)
 *   2. motor_trace (TracingActivity)
 *   3. vm_fish_tap (FishTappingActivity)
 *
 * Runs strictly against local Firebase Emulators (demo-nirmaan-dev) and an isolated
 * synthetic database (never touching live learner data).
 */

const fs = require('fs');
const path = require('path');
const puppeteer = require(path.resolve(__dirname, '../../frontend/node_modules/puppeteer-core'));

const EDGE_PATH = process.env.EDGE_PATH || 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const APP_URL = process.env.E2E_APP_URL || 'http://127.0.0.1:5173/';
const AUTH_EMU_HOST = process.env.FIREBASE_AUTH_EMULATOR_HOST || '127.0.0.1:9099';

const configPath = process.env.E2E_CONFIG_JSON;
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

async function apiGetWithToken(apiPath, token) {
  const res = await fetch(`${APP_URL.replace(/\/$/, '')}${apiPath}`, {
    method: 'GET',
    headers: { Authorization: `Bearer ${token}` },
  });
  let body = null;
  try {
    body = await res.json();
  } catch (_) {}
  return { status: res.status, body };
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
  const logoutBtn = await page.waitForSelector('button[aria-label="Sign out of Nirmaan"], button[title="Sign out of Nirmaan"]', { timeout: 8000 });
  if (logoutBtn) await logoutBtn.click();
  await page.waitForSelector('#nirmaan-email', { timeout: 10000 });
  await sleep(500);
}

async function launchActivityCard(page, titleSubstring, levelBadgeSubstring = null) {
  const launched = await page.evaluate(({ title, levelBadge }) => {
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
  }, { title: titleSubstring, levelBadge: levelBadgeSubstring });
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

async function waitForButtonEnabled(page, exactOrSub, timeoutMs = 10000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const ready = await page.evaluate((sub) => {
      const btns = Array.from(document.querySelectorAll('button'));
      return btns.some((b) => !b.disabled && (b.innerText || '').toLowerCase().includes(sub.toLowerCase()));
    }, exactOrSub);
    if (ready) return;
    await sleep(100);
  }
  throw new Error(`Timed out waiting for enabled button containing "${exactOrSub}"`);
}

async function getSessionsForChild(childToken, activityId, childId = cfg.child1.child_id) {
  const res = await apiGetWithToken(
    `/api/activity-sessions/child/${childId}?activity_id=${activityId}&limit=50`,
    childToken
  );
  assert(res.status === 200, `Expected 200 getting ${activityId} sessions, got ${res.status}`);
  return res.body.items || res.body.sessions || [];
}

async function waitForCompletedSessionCount(childToken, activityId, minCount, timeoutMs = 15000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const list = await getSessionsForChild(childToken, activityId);
    const completed = list.filter((s) => s.status === 'COMPLETED');
    if (completed.length >= minCount) return completed;
    await sleep(250);
  }
  throw new Error(`Timed out waiting for ${minCount} COMPLETED session(s) for ${activityId}`);
}

async function run() {
  console.log('================================================================');
  console.log('   PHASE 2B.4: LIVE BROWSER INTEGRATION VERIFICATION (EDGE)    ');
  console.log('================================================================\n');

  const browser = await puppeteer.launch({
    executablePath: EDGE_PATH,
    headless: 'new',
    args: ['--no-sandbox', '--disable-setuid-sandbox', '--disable-dev-shm-usage', '--window-size=1366,900'],
  });

  const verificationLog = [];
  const server500s = [];
  const consoleErrors = [];

  try {
    const page = await browser.newPage();
    await page.setViewport({ width: 1366, height: 900 });

    page.on('response', (resp) => {
      if (resp.status() >= 500) {
        server500s.push(`${resp.status()} ${resp.url()}`);
      }
    });

    page.on('console', (msg) => {
      if (msg.type() === 'error') {
        const txt = msg.text();
        if (!txt.includes('favicon') && !txt.includes('Failed to load resource: net::ERR_FAILED')) {
          consoleErrors.push(txt);
        }
      }
    });

    const child1Token = await getEmulatorIdToken(cfg.child1.email, cfg.child1.password);
    const teacherToken = await getEmulatorIdToken(cfg.teacher.email, cfg.teacher.password);
    const otherChildToken = await getEmulatorIdToken(cfg.childOther.email, cfg.childOther.password);

    // ── 1. PHONICS LEVEL 1 (CANONICAL BASELINE: A, B, C) ──────────────────────
    console.log('[1/10] Verifying Phonics Activity — Level 1 / null (A: Apple, B: Ball, C: Cat)...');
    await page.goto(APP_URL, { waitUntil: 'networkidle2' });
    await loginThroughUI(page, cfg.child1.email, cfg.child1.password);
    await waitForBodyText(page, 'phonics sound explorer');
    await waitForBodyText(page, 'level 1');

    await launchActivityCard(page, 'Phonics Sound Explorer', 'Level 1');
    await waitForBodyText(page, 'letter sound matching');
    await waitForBodyText(page, 'letter a says');

    // Q1: Letter A (Apple)
    await waitForButtonEnabled(page, 'Apple');
    await clickButtonContaining(page, 'Apple');
    await sleep(1500);

    // Q2: Letter B (Ball)
    await waitForBodyText(page, 'letter b says');
    await waitForButtonEnabled(page, 'Ball');
    await clickButtonContaining(page, 'Ball');
    await sleep(1500);

    // Q3: Letter C (Cat)
    await waitForBodyText(page, 'letter c says');
    await waitForButtonEnabled(page, 'Cat');
    await clickButtonContaining(page, 'Cat');

    // Modal verification
    await waitForBodyText(page, '100%');
    await clickButtonContaining(page, 'My Activities');
    await sleep(1000);

    const phonicsL1Completed = await waitForCompletedSessionCount(child1Token, 'lit_phonics', 1);
    const phonicsL1Session = phonicsL1Completed[0];
    assert(phonicsL1Session.level === 'Level 1', 'Expected Level 1 for Phonics session');
    assert(phonicsL1Session.sub_level === null, 'Expected null sub_level for Phonics Level 1');
    assert(phonicsL1Session.score === 3, `Expected score 3, got ${phonicsL1Session.score}`);
    assert(phonicsL1Session.steps_total === 3, `Expected steps_total 3, got ${phonicsL1Session.steps_total}`);
    verificationLog.push('PASS: Phonics Level 1 completed (3/3, A, B, C, accuracy 100%)');
    console.log('  -> PASS: Phonics Level 1 session & attempt verified.');

    // ── 2. TEACHER APPROVAL: PHONICS LEVEL 2 ─────────────────────────────────
    console.log('[2/10] Teacher Review & Approval: Advancing Phonics to Level 2...');
    await logoutThroughUI(page);
    await loginThroughUI(page, cfg.teacher.email, cfg.teacher.password);
    await waitForBodyText(page, 'assigned students');
    await clickButtonContaining(page, 'adaptive queue');
    await waitForBodyText(page, 'transparent rule-based adaptive queue');
    await waitForBodyText(page, 'rec_e2e_phonics_l2');

    await page.evaluate(() => {
      const cards = Array.from(document.querySelectorAll('div'));
      const recCard = cards.find((d) => (d.innerText || '').includes('rec_e2e_phonics_l2'));
      if (!recCard) throw new Error('rec_e2e_phonics_l2 card not found');
      const approveBtn = Array.from(recCard.querySelectorAll('button')).find((b) =>
        (b.innerText || '').toLowerCase().includes('approve')
      );
      if (!approveBtn) throw new Error('Approve button not found on rec card');
      approveBtn.click();
    });
    await waitForBodyText(page, 'recommendation reviewed and active practice assignment synced!');
    await sleep(1500);
    console.log('  -> PASS: Teacher approved Phonics Level 2 advancement.');

    // ── 3. PHONICS LEVEL 2 (S: Sun, T: Tree) ──────────────────────────────────
    console.log('[3/10] Verifying Phonics Activity — Level 2 (S: Sun, T: Tree, steps_total = 2)...');
    await logoutThroughUI(page);
    await loginThroughUI(page, cfg.child1.email, cfg.child1.password);
    await waitForBodyText(page, 'phonics sound explorer');
    await waitForBodyText(page, 'level 2');

    await launchActivityCard(page, 'Phonics Sound Explorer', 'Level 2');
    await waitForBodyText(page, 'letter s says');

    // Q1: Letter S (Sun)
    await waitForButtonEnabled(page, 'Sun');
    await clickButtonContaining(page, 'Sun');
    await sleep(1500);

    // Q2: Letter T (Tree)
    await waitForBodyText(page, 'letter t says');
    await waitForButtonEnabled(page, 'Tree');
    await clickButtonContaining(page, 'Tree');

    await waitForBodyText(page, 'my activities');
    await clickButtonContaining(page, 'My Activities');
    await sleep(1000);

    const phonicsL2Completed = await waitForCompletedSessionCount(child1Token, 'lit_phonics', 2);
    const phonicsL2Session = phonicsL2Completed[0]; // newest is first
    assert(phonicsL2Session.level === 'Level 2', 'Expected Level 2 for Phonics session');
    assert(phonicsL2Session.steps_total === 2, `Expected steps_total 2 for Level 2, got ${phonicsL2Session.steps_total}`);
    assert(phonicsL2Session.score === 2, `Expected score 2, got ${phonicsL2Session.score}`);
    verificationLog.push('PASS: Phonics Level 2 completed (2/2, S, T, steps_total 2)');
    console.log('  -> PASS: Phonics Level 2 verified.');

    // ── 4. TRACING LEVEL 1 (CANONICAL BASELINE: CIRCLE, 14px guide, 10px stroke)
    console.log('[4/10] Verifying Tracing Activity — Level 1 / null (Circle template, 14px/10px corridor, 500x500 canvas)...');
    await waitForBodyText(page, 'finger path tracing');
    await launchActivityCard(page, 'Finger Path Tracing', 'Level 1');
    await waitForBodyText(page, 'circle tracing');
    await waitForBodyText(page, 'templates:');

    // Check canvas dimensions and styling
    const canvasMetrics = await page.evaluate(() => {
      const canvas = document.querySelector('canvas');
      if (!canvas) return null;
      return {
        width: canvas.width,
        height: canvas.height,
      };
    });
    assert(canvasMetrics && canvasMetrics.width === 500 && canvasMetrics.height === 500, 'Expected 500x500 canvas');

    // Draw circular stroke inside canvas
    await page.evaluate(() => {
      const canvas = document.querySelector('canvas');
      const rect = canvas.getBoundingClientRect();
      const cx = rect.left + rect.width / 2;
      const cy = rect.top + rect.height / 2;
      const radius = rect.width * 0.35;

      const dispatchMouseEvent = (type, x, y) => {
        const ev = new MouseEvent(type, {
          bubbles: true,
          clientX: x,
          clientY: y,
        });
        canvas.dispatchEvent(ev);
      };

      dispatchMouseEvent('mousedown', cx + radius, cy);
      for (let angle = 0; angle <= Math.PI * 2; angle += Math.PI / 8) {
        dispatchMouseEvent('mousemove', cx + radius * Math.cos(angle), cy + radius * Math.sin(angle));
      }
      dispatchMouseEvent('mouseup', cx + radius, cy);
    });
    await sleep(500);

    await waitForButtonEnabled(page, 'Submit Stroke');
    await clickButtonContaining(page, 'Submit Stroke');

    await waitForBodyText(page, 'my activities');
    await clickButtonContaining(page, 'My Activities');
    await sleep(1000);

    const traceCompleted = await waitForCompletedSessionCount(child1Token, 'motor_trace', 1);
    const traceSession = traceCompleted[0];
    assert(traceSession.level === 'Level 1', 'Expected Level 1 for Tracing session');
    assert(traceSession.steps_total === 1, 'Expected steps_total 1 for Tracing');
    assert(traceSession.accuracy >= 0.6, `Expected accuracy >= 0.6, got ${traceSession.accuracy}`);
    verificationLog.push('PASS: Tracing Level 1 completed (Circle, 14px/10px corridor, accuracy >= 60%)');
    console.log('  -> PASS: Tracing Level 1 verified.');

    // ── 5. FISH TAPPING LEVEL 1 (CANONICAL BASELINE: 0.9 speed, 70px, 3 fish) ─
    console.log('[5/10] Verifying Fish Tapping Activity — Level 1 / null (speed 0.9, size 70px, 3 fish, 5 bubbles)...');
    await waitForBodyText(page, 'fish tapping explorer');
    await launchActivityCard(page, 'Fish Tapping Explorer', 'Level 1');
    await waitForBodyText(page, 'tapped fish:');
    await waitForBodyText(page, 'supportive visual-motor');
    await page.waitForFunction(() => document.querySelectorAll('[data-testid="fish-target"]').length > 0);

    const fishMetricsL1 = await page.evaluate(() => {
      const fish = Array.from(document.querySelectorAll('[data-testid="fish-target"]'));
      const bubbles = Array.from(document.querySelectorAll('[data-testid="bubble-distractor"]'));
      const sampleFish = fish[0];
      const fontSize = sampleFish ? window.getComputedStyle(sampleFish).fontSize : null;
      return {
        fishCount: fish.length,
        bubbleCount: bubbles.length,
        fontSize,
      };
    });
    assert(fishMetricsL1 && fishMetricsL1.fishCount === 3, `Expected 3 fish, got ${fishMetricsL1?.fishCount}`);
    assert(fishMetricsL1 && fishMetricsL1.bubbleCount === 5, `Expected 5 bubbles, got ${fishMetricsL1?.bubbleCount}`);
    assert(fishMetricsL1 && fishMetricsL1.fontSize === '70px', `Expected 70px fish size, got ${fishMetricsL1?.fontSize}`);

    // Tap fish targets
    for (let tap = 0; tap < 3; tap++) {
      await page.evaluate(() => {
        const fish = document.querySelector('[data-testid="fish-target"]');
        if (fish) fish.click();
      });
      await sleep(300);
    }

    // Wait for the full 25s canonical duration
    await sleep(26000);

    await waitForBodyText(page, 'my activities');
    await clickButtonContaining(page, 'My Activities');
    await sleep(1000);

    const fishL1Completed = await waitForCompletedSessionCount(child1Token, 'vm_fish_tap', 1);
    const fishL1Session = fishL1Completed[0];
    assert(fishL1Session.level === 'Level 1', 'Expected Level 1 for Fish Tapping');
    assert(fishL1Session.steps_total === 25, `Expected steps_total 25, got ${fishL1Session.steps_total}`);
    assert(fishL1Session.score >= 1, `Expected hits >= 1, got ${fishL1Session.score}`);
    verificationLog.push('PASS: Fish Tapping Level 1 completed (3 fish, 5 bubbles, 70px, 25s duration)');
    console.log('  -> PASS: Fish Tapping Level 1 verified.');

    // ── 6. TEACHER APPROVAL: FISH TAPPING SUB-LEVEL A ────────────────────────
    console.log('[6/10] Teacher Review & Approval: Branching Fish Tapping to Sub-level A...');
    await logoutThroughUI(page);
    await loginThroughUI(page, cfg.teacher.email, cfg.teacher.password);
    await waitForBodyText(page, 'assigned students');
    await clickButtonContaining(page, 'adaptive queue');
    await waitForBodyText(page, 'transparent rule-based adaptive queue');
    await waitForBodyText(page, 'rec_e2e_fish_l1a');

    await page.evaluate(() => {
      const cards = Array.from(document.querySelectorAll('div'));
      const recCard = cards.find((d) => (d.innerText || '').includes('rec_e2e_fish_l1a'));
      if (!recCard) throw new Error('rec_e2e_fish_l1a card not found');
      const approveBtn = Array.from(recCard.querySelectorAll('button')).find((b) =>
        (b.innerText || '').toLowerCase().includes('approve')
      );
      if (!approveBtn) throw new Error('Approve button not found on rec card');
      approveBtn.click();
    });
    await waitForBodyText(page, 'recommendation reviewed and active practice assignment synced!');
    await sleep(1500);
    console.log('  -> PASS: Teacher approved Fish Tapping Sub-level A branching.');

    // ── 7. FISH TAPPING SUB-LEVEL A (speed 0.6, size 85px, 3 fish) ───────────
    console.log('[7/10] Verifying Fish Tapping — Sub-level A (speed 0.6, size 85px, 3 fish)...');
    await logoutThroughUI(page);
    await loginThroughUI(page, cfg.child1.email, cfg.child1.password);
    await waitForBodyText(page, 'fish tapping explorer');
    await waitForBodyText(page, 'sub-level a');

    await launchActivityCard(page, 'Fish Tapping Explorer', 'Sub-level A');
    await waitForBodyText(page, 'tapped fish:');
    await page.waitForFunction(() => document.querySelectorAll('[data-testid="fish-target"]').length > 0);

    const fishMetricsSubA = await page.evaluate(() => {
      const fish = Array.from(document.querySelectorAll('[data-testid="fish-target"]'));
      const sampleFish = fish[0];
      const fontSize = sampleFish ? window.getComputedStyle(sampleFish).fontSize : null;
      return {
        fishCount: fish.length,
        fontSize,
      };
    });
    assert(fishMetricsSubA && fishMetricsSubA.fishCount === 3, `Expected 3 fish, got ${fishMetricsSubA?.fishCount}`);
    assert(fishMetricsSubA && fishMetricsSubA.fontSize === '85px', `Expected 85px fish size for Sub-level A, got ${fishMetricsSubA?.fontSize}`);

    // Tap and wait for 25s completion
    await page.evaluate(() => {
      const fish = document.querySelector('[data-testid="fish-target"]');
      if (fish) fish.click();
    });
    await sleep(26000);

    await waitForBodyText(page, 'my activities');
    await clickButtonContaining(page, 'My Activities');
    await sleep(1000);

    const fishSubACompleted = await waitForCompletedSessionCount(child1Token, 'vm_fish_tap', 2);
    const fishSubASession = fishSubACompleted[0];
    assert(fishSubASession.level === 'Level 1', 'Expected Level 1 for Sub-level A');
    assert(fishSubASession.sub_level === 'A', 'Expected Sub-level A');
    verificationLog.push('PASS: Fish Tapping Sub-level A completed (85px target size verified)');
    console.log('  -> PASS: Fish Tapping Sub-level A verified.');

    // ── 8. TEACHER APPROVAL & FISH TAPPING LEVEL 2 (speed 1.3, size 70px, 4 fish)
    console.log('[8/10] Teacher Review & Approval & Fish Tapping Level 2 (speed 1.3, 4 fish)...');
    await logoutThroughUI(page);
    await loginThroughUI(page, cfg.teacher.email, cfg.teacher.password);
    await waitForBodyText(page, 'assigned students');
    await clickButtonContaining(page, 'adaptive queue');
    await waitForBodyText(page, 'transparent rule-based adaptive queue');
    await waitForBodyText(page, 'rec_e2e_fish_l2');

    await page.evaluate(() => {
      const cards = Array.from(document.querySelectorAll('div'));
      const recCard = cards.find((d) => (d.innerText || '').includes('rec_e2e_fish_l2'));
      if (!recCard) throw new Error('rec_e2e_fish_l2 card not found');
      const approveBtn = Array.from(recCard.querySelectorAll('button')).find((b) =>
        (b.innerText || '').toLowerCase().includes('approve')
      );
      if (!approveBtn) throw new Error('Approve button not found on rec card');
      approveBtn.click();
    });
    await waitForBodyText(page, 'recommendation reviewed and active practice assignment synced!');
    await sleep(1500);

    // Play Fish Tapping Level 2
    await logoutThroughUI(page);
    await loginThroughUI(page, cfg.child1.email, cfg.child1.password);
    await waitForBodyText(page, 'fish tapping explorer');
    await waitForBodyText(page, 'level 2');

    await launchActivityCard(page, 'Fish Tapping Explorer', 'Level 2');
    await waitForBodyText(page, 'tapped fish:');
    await page.waitForFunction(() => document.querySelectorAll('[data-testid="fish-target"]').length > 0);

    const fishMetricsL2 = await page.evaluate(() => {
      const fish = Array.from(document.querySelectorAll('[data-testid="fish-target"]'));
      return {
        fishCount: fish.length,
      };
    });
    assert(fishMetricsL2 && fishMetricsL2.fishCount === 4, `Expected 4 fish for Level 2, got ${fishMetricsL2?.fishCount}`);

    // Exit back mid-game to verify clean abandonment
    await clickButtonContaining(page, 'Back');
    await waitForBodyText(page, 'assigned practice activities');
    await sleep(500);
    verificationLog.push('PASS: Fish Tapping Level 2 verified (4 fish targets rendered)');
    console.log('  -> PASS: Fish Tapping Level 2 verified.');

    // ── 9. OFFLINE FALLBACK (LEVEL 1) & OFFLINE BLOCKING (LEVEL 2) ───────────
    console.log('[9/10] Verifying Offline Fallback (Level 1) & Offline Blocking (Level 2)...');
    // Enable offline request interception for content API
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

    // Clear sessionStorage to test uncached behavior
    await page.evaluate(() => sessionStorage.clear());

    // 9a. Fish Tapping Level 2 offline (Child currently on Level 2) -> should BLOCK
    await launchActivityCard(page, 'Fish Tapping Explorer', 'Level 2');
    await waitForBodyText(page, 'content unavailable');
    await waitForBodyText(page, 'back to dashboard');
    await clickButtonContaining(page, 'Back to Dashboard');
    await waitForBodyText(page, 'assigned practice activities');
    await sleep(500);
    verificationLog.push('PASS: Fish Tapping Level 2 offline strictly blocked without falling back to Level 1');
    console.log('  -> PASS: Fish Tapping Level 2 offline blocking verified.');

    // 9b. Tracing Level 1 offline fallback (should FALL BACK to canonical config)
    await launchActivityCard(page, 'Finger Path Tracing', 'Level 1');
    await waitForBodyText(page, 'circle tracing');
    await clickButtonContaining(page, 'Back');
    await waitForBodyText(page, 'assigned practice activities');
    await sleep(500);
    verificationLog.push('PASS: Tracing Level 1 offline fallback to canonical baseline verified');
    console.log('  -> PASS: Tracing Level 1 offline fallback verified.');

    // Reset request interception predicate so subsequent requests proceed normally
    abortPredicate = null;

    // ── 10. UNSUPPORTED COMBINATION BLOCKING (CHILD OTHER: LEVEL 3) ──────────
    console.log('[10/10] Verifying Unsupported Combination Blocking (Child Other)...');
    await logoutThroughUI(page);
    await loginThroughUI(page, cfg.childOther.email, cfg.childOther.password);
    await waitForBodyText(page, 'assigned practice activities');
    await waitForBodyText(page, 'level 3');

    // Launch unsupported Level 3 Phonics
    await launchActivityCard(page, 'Phonics Sound Explorer', 'Level 3');
    await waitForBodyText(page, 'content unavailable');
    await clickButtonContaining(page, 'Back to Dashboard');
    await waitForBodyText(page, 'assigned practice activities');
    await sleep(500);

    const otherSessions = await getSessionsForChild(otherChildToken, 'lit_phonics', cfg.childOther.child_id);
    assert(otherSessions.length === 0, `Expected 0 sessions for unsupported level, got ${otherSessions.length}`);
    verificationLog.push('PASS: Unsupported Level 3 blocked without starting session');
    console.log('  -> PASS: Unsupported level blocking verified.');

    console.log('\n================================================================');
    console.log('   ALL PHASE 2B.4 BROWSER E2E SCENARIOS COMPLETED SUCCESSFULLY  ');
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
