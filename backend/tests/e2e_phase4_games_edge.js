/**
 * Phase 4 Step 4 Real Browser Six-Game E2E Verification
 *
 * Exercises all six existing learning activities inside Microsoft Edge via Puppeteer-core
 * against the local Firebase Emulators (`demo-nirmaan-dev`), FastAPI backend, and Vite dev server.
 *
 * Verifies for every game:
 *   1. Child login & assigned activity cards visible
 *   2. Activity launch creates a backend STARTED session
 *   3. Interactive gameplay persists IN_PROGRESS checkpoints
 *   4. Explicit mid-game Back exit records ABANDONED without an AttemptRecord (Counting abandon test)
 *   5. Full completion creates COMPLETED session + exactly one AttemptRecord (no legacy POST /api/attempts)
 *   6. Cross-child unauthorized access to session history returns HTTP 403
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
}

async function launchActivityCardByTitle(page, titleSubstring) {
  const launched = await page.evaluate((sub) => {
    const cards = Array.from(document.querySelectorAll('div'));
    const card = cards.find((d) => {
      const playBtns = Array.from(d.querySelectorAll('button')).filter((b) =>
        (b.innerText || '').toLowerCase().includes('play activity')
      );
      return (
        playBtns.length === 1 &&
        (d.innerText || '').toLowerCase().includes(sub.toLowerCase())
      );
    });
    if (!card) return false;
    const playBtns = Array.from(card.querySelectorAll('button'));
    const btn = playBtns.find((b) => (b.innerText || '').toLowerCase().includes('play activity'));
    if (!btn) return false;
    btn.click();
    return true;
  }, titleSubstring);
  assert(launched, `Could not launch activity card containing "${titleSubstring}"`);
}

async function clickButtonExact(page, exactText) {
  const clicked = await page.evaluate((target) => {
    const btns = Array.from(document.querySelectorAll('button'));
    const match = btns.find((b) => !b.disabled && (b.innerText || '').trim() === target);
    if (!match) return false;
    match.click();
    return true;
  }, exactText);
  assert(clicked, `Expected enabled button with exact text "${exactText}"`);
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

async function getSessionsForChild(childToken, activityId) {
  const res = await apiGetWithToken(
    `/api/activity-sessions/child/${cfg.child1.child_id}?activity_id=${activityId}&limit=20`,
    childToken
  );
  assert(res.status === 200, `Expected 200 getting ${activityId} sessions, got ${res.status}`);
  return res.body.items || res.body.sessions || [];
}

async function waitForSessionState(childToken, activityId, statusFilter, minCount = 1, timeoutMs = 15000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const list = await getSessionsForChild(childToken, activityId);
    const matches = list.filter((s) => s.status === statusFilter);
    if (matches.length >= minCount) return matches;
    await sleep(200);
  }
  throw new Error(`Timed out waiting for ${minCount} ${statusFilter} session(s) for ${activityId}`);
}

async function run() {
  const browser = await puppeteer.launch({
    executablePath: EDGE_PATH,
    headless: 'new',
    args: ['--no-sandbox', '--disable-setuid-sandbox', '--disable-dev-shm-usage', '--window-size=1366,900'],
  });

  const legacyAttemptsRequests = [];
  const server500s = [];
  const consoleErrors = [];

  try {
    const page = await browser.newPage();
    await page.setViewport({ width: 1366, height: 900 });

    page.on('request', (req) => {
      const url = req.url();
      if (url.includes('/api/attempts') && req.method() === 'POST') {
        legacyAttemptsRequests.push(url);
      }
    });
    page.on('response', (resp) => {
      if (resp.status() >= 500) {
        server500s.push(`${resp.status()} ${resp.url()}`);
      }
    });
    page.on('console', (msg) => {
      if (msg.type() === 'error') {
        const txt = msg.text();
        if (!txt.includes('favicon')) {
          consoleErrors.push(txt);
        }
      }
    });

    const child1Token = await getEmulatorIdToken(cfg.child1.email, cfg.child1.password);
    const otherChildToken = await getEmulatorIdToken(cfg.childOther.email, cfg.childOther.password);

    // 1. Login as child1 & verify all 6 assigned games appear
    await page.goto(APP_URL, { waitUntil: 'networkidle2' });
    await loginThroughUI(page, cfg.child1.email, cfg.child1.password);
    await waitForBodyText(page, 'count friendly animals');
    await waitForBodyText(page, 'market store & money');
    await waitForBodyText(page, 'phonics sound explorer');
    await waitForBodyText(page, 'finger path tracing');
    await waitForBodyText(page, 'fish tapping explorer');
    await waitForBodyText(page, 'animal & car memory match');

    // 2. Game 1 (math_counting): mid-run abandon + full completion
    await launchActivityCardByTitle(page, 'Count Friendly Animals');
    await waitForBodyText(page, 'count the animals');
    await waitForSessionState(child1Token, 'math_counting', 'STARTED', 1);
    await waitForButtonEnabled(page, '3');
    await clickButtonExact(page, '3');
    await sleep(300);
    await waitForSessionState(child1Token, 'math_counting', 'IN_PROGRESS', 1);
    await clickButtonContaining(page, 'back');
    await waitForBodyText(page, 'count friendly animals');
    const abandonedCnt = await waitForSessionState(child1Token, 'math_counting', 'ABANDONED', 1);
    assert(!abandonedCnt[0].attempt_id, 'ABANDONED session must not create an AttemptRecord');

    // Relaunch and complete all 3 questions (3, 4, 2)
    await launchActivityCardByTitle(page, 'Count Friendly Animals');
    await waitForBodyText(page, 'count the animals');
    for (const ans of ['3', '4', '2']) {
      await waitForButtonEnabled(page, ans);
      await clickButtonExact(page, ans);
      await sleep(1350);
    }
    await waitForBodyText(page, 'outstanding work!');
    await clickButtonContaining(page, 'my activities');
    await waitForBodyText(page, 'count friendly animals');
    const compCnt = await waitForSessionState(child1Token, 'math_counting', 'COMPLETED', 1);
    assert(compCnt.length === 1, 'Expected exactly 1 COMPLETED Counting session');
    assert(compCnt[0].assignment_id === 'assign_p4_cnt', 'Expected Counting assignment_id linkage');
    assert(Boolean(compCnt[0].attempt_id), 'Expected linked AttemptRecord on Counting completion');

    // 3. Game 2 (math_money): full completion (₹5, ₹3, ₹10)
    await launchActivityCardByTitle(page, 'Market Store & Money');
    await waitForBodyText(page, 'market store');
    for (const ans of ['₹5', '₹3', '₹10']) {
      await waitForButtonEnabled(page, ans);
      await clickButtonExact(page, ans);
      await sleep(1550);
    }
    await waitForBodyText(page, 'outstanding work!');
    await clickButtonContaining(page, 'my activities');
    await waitForBodyText(page, 'market store & money');
    const compMoney = await waitForSessionState(child1Token, 'math_money', 'COMPLETED', 1);
    assert(compMoney.length === 1, 'Expected 1 COMPLETED Money session');
    assert(compMoney[0].assignment_id === 'assign_p4_money', 'Expected Money assignment_id linkage');
    assert(Boolean(compMoney[0].attempt_id), 'Expected linked AttemptRecord on Money completion');

    // 4. Game 3 (lit_phonics): full completion (Apple, Ball, Cat)
    await launchActivityCardByTitle(page, 'Phonics Sound Explorer');
    await waitForBodyText(page, 'letter sound matching');
    for (const word of ['apple', 'ball', 'cat']) {
      await waitForButtonEnabled(page, word);
      await clickButtonContaining(page, word);
      await sleep(1450);
    }
    await waitForBodyText(page, 'outstanding work!');
    await clickButtonContaining(page, 'my activities');
    await waitForBodyText(page, 'phonics sound explorer');
    const compPhonics = await waitForSessionState(child1Token, 'lit_phonics', 'COMPLETED', 1);
    assert(compPhonics.length === 1, 'Expected 1 COMPLETED Phonics session');
    assert(compPhonics[0].assignment_id === 'assign_p4_phonics', 'Expected Phonics assignment_id linkage');
    assert(Boolean(compPhonics[0].attempt_id), 'Expected linked AttemptRecord on Phonics completion');

    // 5. Game 4 (motor_trace): canvas stroke + OpenCV analysis + Submit Stroke
    await launchActivityCardByTitle(page, 'Finger Path Tracing');
    await waitForBodyText(page, 'circle tracing');
    await waitForSessionState(child1Token, 'motor_trace', 'STARTED', 1);
    const box = await page.$eval('canvas', (c) => {
      const r = c.getBoundingClientRect();
      return { x: r.left, y: r.top, w: r.width, h: r.height };
    });
    const cx = box.x + box.w / 2;
    const cy = box.y + box.h / 2;
    const r = Math.min(box.w, box.h) * 0.35;
    await page.mouse.move(cx + r, cy);
    await page.mouse.down();
    for (let i = 1; i <= 16; i += 1) {
      const angle = (i / 16) * Math.PI * 2;
      await page.mouse.move(cx + Math.cos(angle) * r, cy + Math.sin(angle) * r);
    }
    await page.mouse.up();
    await waitForBodyText(page, 'opencv contour accuracy');
    await waitForSessionState(child1Token, 'motor_trace', 'IN_PROGRESS', 1);
    await clickButtonContaining(page, 'submit stroke');
    await waitForBodyText(page, 'opencv path accuracy');
    await clickButtonContaining(page, 'my activities');
    await waitForBodyText(page, 'finger path tracing');
    const compTrace = await waitForSessionState(child1Token, 'motor_trace', 'COMPLETED', 1);
    assert(compTrace.length === 1, 'Expected 1 COMPLETED Tracing session');
    assert(compTrace[0].assignment_id === 'assign_p4_trace', 'Expected Tracing assignment_id linkage');
    assert(Boolean(compTrace[0].attempt_id), 'Expected linked AttemptRecord on Tracing completion');

    // 6. Game 5 (vm_fish_tap): tap moving fish + let 25s real browser timer complete
    await launchActivityCardByTitle(page, 'Fish Tapping Explorer');
    await waitForBodyText(page, 'tapped fish:');
    await waitForSessionState(child1Token, 'vm_fish_tap', 'STARTED', 1);
    for (let tap = 0; tap < 3; tap += 1) {
      await page.evaluate(() => {
        const fishBtns = Array.from(document.querySelectorAll('button')).filter((b) =>
          ['🐠', '🐟', '🐡'].includes((b.innerText || '').trim())
        );
        if (fishBtns.length > 0 && !fishBtns[0].disabled) fishBtns[0].click();
      });
      await sleep(300);
    }
    await waitForBodyText(page, 'you completed this supportive practice session.', 35000);
    await clickButtonContaining(page, 'my activities');
    await waitForBodyText(page, 'fish tapping explorer');
    const compFish = await waitForSessionState(child1Token, 'vm_fish_tap', 'COMPLETED', 1);
    assert(compFish.length === 1, 'Expected 1 COMPLETED Fish Tapping session');
    assert(compFish[0].items_correct >= 1, `Expected real hits persisted cleanly, got ${compFish[0].items_correct}`);
    assert(compFish[0].assignment_id === 'assign_p4_fish', 'Expected Fish Tapping assignment_id linkage');
    assert(Boolean(compFish[0].attempt_id), 'Expected linked AttemptRecord on Fish Tapping completion');

    // 7. Game 6 (mem_cards): flip cards using visible emoji memory until 3/3 matches complete
    await launchActivityCardByTitle(page, 'Animal & Car Memory Match');
    await waitForBodyText(page, 'card matching');
    await waitForSessionState(child1Token, 'mem_cards', 'STARTED', 1);
    const knownEmoji = new Map();
    let safetySteps = 0;
    while (safetySteps < 15) {
      safetySteps += 1;
      const doneText = await page.evaluate(() => (document.body.innerText || '').toLowerCase());
      if (doneText.includes('you completed this supportive practice session.')) break;

      // Pick first unknown unflipped card
      const unflipped = await page.evaluate(() => {
        const cardBtns = Array.from(document.querySelectorAll('button')).filter((b) =>
          (b.className || '').includes('h-36')
        );
        return cardBtns.map((b, i) => ({
          i,
          flipped: (b.className || '').includes('bg-emerald-100') || (b.className || '').includes('bg-white'),
          matched: (b.className || '').includes('bg-emerald-100'),
        }));
      });

      const targetIndices = [];
      for (const [emoji, idxs] of knownEmoji.entries()) {
        const activePair = idxs.filter((idx) => unflipped[idx] && !unflipped[idx].matched);
        if (activePair.length >= 2) {
          targetIndices.push(activePair[0], activePair[1]);
          break;
        }
      }

      if (targetIndices.length === 2) {
        for (const idx of targetIndices) {
          await page.evaluate((k) => {
            const cardBtns = Array.from(document.querySelectorAll('button')).filter((b) =>
              (b.className || '').includes('h-36')
            );
            cardBtns[k]?.click();
          }, idx);
          await sleep(120);
        }
        await sleep(300);
        continue;
      }

      const nextUnknown = unflipped.filter((c) => !c.matched && !knownEmojiHas(knownEmoji, c.i));
      const pick = nextUnknown[0] || unflipped.find((c) => !c.matched);
      if (!pick) break;
      await page.evaluate((k) => {
        const cardBtns = Array.from(document.querySelectorAll('button')).filter((b) =>
          (b.className || '').includes('h-36')
        );
        cardBtns[k]?.click();
      }, pick.i);
      await sleep(150);
      const revealedText = await page.evaluate((k) => {
        const cardBtns = Array.from(document.querySelectorAll('button')).filter((b) =>
          (b.className || '').includes('h-36')
        );
        return (cardBtns[k]?.innerText || '').trim();
      }, pick.i);
      if (revealedText) {
        const arr = knownEmoji.get(revealedText) || [];
        if (!arr.includes(pick.i)) arr.push(pick.i);
        knownEmoji.set(revealedText, arr);
      }

      // If known pair now exists, pick second of pair; otherwise pick another unknown card
      const pairSecond = (knownEmoji.get(revealedText) || []).find((idx) => idx !== pick.i);
      const secondIdx =
        pairSecond !== undefined
          ? pairSecond
          : (unflipped.find((c) => !c.matched && c.i !== pick.i && !knownEmojiHas(knownEmoji, c.i)) ||
              unflipped.find((c) => !c.matched && c.i !== pick.i))?.i;

      if (secondIdx !== undefined) {
        await page.evaluate((k) => {
          const cardBtns = Array.from(document.querySelectorAll('button')).filter((b) =>
            (b.className || '').includes('h-36')
          );
          cardBtns[k]?.click();
        }, secondIdx);
        await sleep(150);
        const rev2 = await page.evaluate((k) => {
          const cardBtns = Array.from(document.querySelectorAll('button')).filter((b) =>
            (b.className || '').includes('h-36')
          );
          return (cardBtns[k]?.innerText || '').trim();
        }, secondIdx);
        if (rev2) {
          const arr2 = knownEmoji.get(rev2) || [];
          if (!arr2.includes(secondIdx)) arr2.push(secondIdx);
          knownEmoji.set(rev2, arr2);
        }
        await sleep(1050);
      }
    }
    await waitForBodyText(page, 'you completed this supportive practice session.', 15000);
    await clickButtonContaining(page, 'my activities');
    const compMem = await waitForSessionState(child1Token, 'mem_cards', 'COMPLETED', 1);
    assert(compMem.length === 1, 'Expected 1 COMPLETED Memory Cards session');
    assert(compMem[0].activity_metrics.total_flips >= 6, 'Expected >= 6 total flips');
    assert(compMem[0].assignment_id === 'assign_p4_mem', 'Expected Memory assignment_id linkage');
    assert(Boolean(compMem[0].attempt_id), 'Expected linked AttemptRecord on Memory completion');

    // 8. Cross-child unauthorized access blocked (HTTP 403)
    const unauth = await apiGetWithToken(`/api/activity-sessions/child/${cfg.child1.child_id}`, otherChildToken);
    assert(unauth.status === 403, `Expected 403 cross-child session access denial, got ${unauth.status}`);

    // 9. Global invariants: zero legacy POST /api/attempts and zero server 500s
    assert(legacyAttemptsRequests.length === 0, `Expected 0 legacy POST /api/attempts, got ${legacyAttemptsRequests.length}`);
    assert(server500s.length === 0, `Unexpected HTTP 5xx errors: ${JSON.stringify(server500s)}`);
    assert(consoleErrors.length === 0, `Unexpected browser console errors: ${JSON.stringify(consoleErrors)}`);

    console.log(
      JSON.stringify(
        {
          status: 'PASSED',
          games_verified: ['math_counting', 'math_money', 'lit_phonics', 'motor_trace', 'vm_fish_tap', 'mem_cards'],
          counting_abandoned_and_completed: [abandonedCnt.length, compCnt.length],
          legacy_attempts_calls: legacyAttemptsRequests.length,
          cross_child_status: unauth.status,
        },
        null,
        2
      )
    );
  } finally {
    await browser.close();
  }
}

function knownEmojiHas(map, idx) {
  for (const arr of map.values()) {
    if (arr.includes(idx)) return true;
  }
  return false;
}

run().catch((err) => {
  console.error('PHASE 4 BROWSER E2E FAILED:', err);
  process.exit(1);
});

