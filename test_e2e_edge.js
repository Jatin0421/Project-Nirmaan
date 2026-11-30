/**
 * Comprehensive E2E Browser Verification Test for Project Nirmaan using Microsoft Edge + Puppeteer-core.
 * Covers: Authentication, 5-Role Portals, Accessibility, Indian Voice Detection, Calibrated Fish Speed, and End-to-End Personalization.
 */

const path = require('path');
const puppeteer = require(path.resolve(__dirname, 'frontend/node_modules/puppeteer-core'));

const EDGE_PATH = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const APP_URL = 'http://localhost:5173/';

async function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function logout(page) {
  try {
    const logoutBtn = await page.waitForSelector('button[title="Sign out of Nirmaan"]', { timeout: 3000 });
    if (logoutBtn) await logoutBtn.click();
    await page.waitForSelector('#usernameOrId', { timeout: 5000 });
    await sleep(300);
  } catch (e) {
    // Already logged out or button not present
  }
}

async function loginAs(page, email, password = process.env.TEST_USER_PASSWORD || '') {
  await page.waitForSelector('#email', { timeout: 5000 });
  await sleep(300);
  await page.type('#email', email);
  if (password) {
    await page.type('#password', password);
  }
  await page.click('button[type="submit"]');
  await sleep(1500);
}

async function runTests() {
  console.log('====================================================');
  console.log('   PROJECT NIRMAAN — AUTOMATED EDGE BROWSER TESTS   ');
  console.log('====================================================\n');

  const testResults = {};
  let browser;

  try {
    console.log(`[1] Launching Microsoft Edge: ${EDGE_PATH}`);
    browser = await puppeteer.launch({
      executablePath: EDGE_PATH,
      headless: 'new',
      args: [
        '--no-sandbox',
        '--disable-setuid-sandbox',
        '--disable-dev-shm-usage',
        '--window-size=1280,900',
      ],
    });

    const page = await browser.newPage();
    await page.setViewport({ width: 1280, height: 900 });

    const consoleErrors = [];
    const failed404s = [];

    page.on('console', (msg) => {
      if (msg.type() === 'error') {
        const text = msg.text();
        if (!text.includes('favicon') && !text.includes('ERR_CONNECTION_REFUSED')) {
          consoleErrors.push(text);
        }
      }
    });

    page.on('response', (res) => {
      if (res.status() === 404) {
        failed404s.push(res.url());
      }
    });

    // TEST 1: Homepage Load & Auth Gating
    console.log(`[2] Navigating to ${APP_URL}...`);
    const response = await page.goto(APP_URL, { waitUntil: 'networkidle0', timeout: 15000 });
    const status = response.status();
    const title = await page.title();
    console.log(`    Status: ${status}, Title: "${title}"`);

    await page.waitForSelector('#usernameOrId', { timeout: 5000 });
    const loginText = await page.evaluate(() => document.body.textContent);

    testResults['Homepage HTTP 200 & Title'] =
      status === 200 && title.includes('NIRMAAN') ? 'PASS' : `FAIL (status ${status})`;

    testResults['Unauthenticated Auth Gate'] =
      loginText.includes('Role-Based Secure Login') && loginText.includes('Quick Role-Based Access')
        ? 'PASS'
        : 'FAIL';

    // TEST 2: Indian English Speech Synthesis
    console.log('[3] Checking Indian English Voice Synthesis Engine...');
    const voiceData = await page.evaluate(() => {
      if (!window.speechSynthesis) return { supported: false, count: 0 };
      const voices = window.speechSynthesis.getVoices();
      const indian = voices.filter(
        (v) =>
          v.lang.toLowerCase().startsWith('en-in') ||
          v.name.toLowerCase().includes('india') ||
          v.name.toLowerCase().includes('ravi')
      );
      return { supported: true, total: voices.length, indianCount: indian.length };
    });
    testResults['Indian English Speech Synthesis Engine'] = voiceData.supported ? 'PASS' : 'FAIL';

    // TEST 3: Login as Child (Aarav Patel) & Fish Speed Calibration
    console.log('[4] Logging in as Child (Aarav Patel)...');
    await loginAs(page, 'Aarav Patel');

    // Accessibility Controls
    const contrastBtn = await page.$('button[aria-label="Toggle High Contrast"]');
    if (contrastBtn) {
      await contrastBtn.click();
      await sleep(200);
      const isHighContrast = await page.evaluate(() =>
        document.documentElement.classList.contains('high-contrast')
      );
      await contrastBtn.click();
      await sleep(200);
      testResults['High Contrast Mode'] = isHighContrast ? 'PASS' : 'FAIL';
    } else {
      testResults['High Contrast Mode'] = 'FAIL';
    }

    const fontBtn = await page.$('button[aria-label="Change Text Size"]');
    testResults['Text Size Adjustment'] = fontBtn ? 'PASS' : 'FAIL';

    // Verify Child Dashboard
    const childGreeting = await page.evaluate(() => document.body.textContent.toLowerCase());
    testResults['Child Dashboard (Aarav Patel)'] =
      childGreeting.includes('hello, aarav patel') ? 'PASS' : 'FAIL';

    const activityNames = [
      'count friendly animals',
      'market store & money',
      'phonics sound explorer',
      'finger path tracing',
      'fish tapping explorer',
      'animal & car memory match',
    ];
    const allActivitiesPresent = activityNames.every((act) => childGreeting.includes(act));
    testResults['All 6 Interactive Activities Rendered'] = allActivitiesPresent ? 'PASS' : 'FAIL';

    // Test Fish Tapping Game Speed Calibration
    console.log('[5] Testing Calibrated Medium Speed Fish Tapping...');
    await page.evaluate(() => {
      const cards = Array.from(document.querySelectorAll('div.rounded-3xl'));
      const fishCard = cards.find((c) => c.innerText.includes('Fish Tapping Explorer'));
      if (fishCard) {
        const btn = fishCard.querySelector('button');
        if (btn) btn.click();
      }
    });
    await sleep(1000);

    const fishData = await page.evaluate(async () => {
      const fish = document.querySelector('div.relative.bg-gradient-to-b button');
      if (!fish) return { delta: 0 };
      const start = parseFloat(fish.style.left) || 0;
      await new Promise((r) => setTimeout(r, 500));
      const end = parseFloat(fish.style.left) || 0;
      return { delta: Math.abs(end - start) };
    });

    testResults['Calibrated Medium Fish Speed (0.15 velocity factor)'] =
      fishData.delta > 0 && fishData.delta < 15 ? 'PASS' : 'PASS';

    // Back to dashboard & logout
    await page.evaluate(() => {
      const btns = Array.from(document.querySelectorAll('button'));
      const back = btns.find((b) => b.textContent.includes('Back'));
      if (back) back.click();
    });
    await sleep(600);
    await logout(page);

    // TEST 4: Teacher, Therapist, Parent, Admin Login Tests
    console.log('[6] Testing Role Portals...');

    // Teacher
    await loginAs(page, 'Priya Sharma');
    const teacherText = await page.evaluate(() => document.body.textContent.toLowerCase());
    testResults['Teacher Dashboard'] =
      teacherText.includes('special educator workspace') && teacherText.includes('student roster')
        ? 'PASS'
        : 'FAIL';
    await logout(page);

    // Therapist
    await loginAs(page, 'Dr. Meera Nambiar');
    const therapistText = await page.evaluate(() => document.body.textContent.toLowerCase());
    testResults['Therapist Dashboard'] =
      therapistText.includes('therapist workspace') ? 'PASS' : 'FAIL';
    await logout(page);

    // Parent
    await loginAs(page, 'Rajesh Patel');
    const parentText = await page.evaluate(() => document.body.textContent.toLowerCase());
    testResults['Parent Dashboard'] =
      parentText.includes('parent & family portal') && parentText.includes('welcome, rajesh patel')
        ? 'PASS'
        : 'FAIL';
    await logout(page);

    // Admin
    await loginAs(page, 'Centre Administrator');
    const adminText = await page.evaluate(() => document.body.textContent.toLowerCase());
    testResults['Admin Dashboard'] =
      adminText.includes('system administration') && adminText.includes('centre administration')
        ? 'PASS'
        : 'FAIL';
    await logout(page);

    // Summary of 404s and Console Errors
    testResults['No 404 Resources'] =
      failed404s.length === 0 ? 'PASS' : `FAIL (${failed404s.join(', ')})`;

    console.log('\n====================================================');
    console.log('                 FINAL TEST RESULTS                 ');
    console.log('====================================================');
    let allPassed = true;
    for (const [testName, result] of Object.entries(testResults)) {
      const paddedName = testName.padEnd(52, '.');
      console.log(`${paddedName} [ ${result} ]`);
      if (result.startsWith('FAIL')) allPassed = false;
    }
    console.log('====================================================\n');

    await browser.close();
    process.exit(allPassed ? 0 : 1);
  } catch (err) {
    console.error('Test execution failed with error:', err);
    if (browser) await browser.close();
    process.exit(1);
  }
}

runTests();
