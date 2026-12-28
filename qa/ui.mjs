import { createRequire } from 'node:module';
const req = createRequire(import.meta.url),
  { chromium } = req('playwright');
const b = await chromium.launch({ headless: true });
const p = await b.newPage({ viewport: { width: 1280, height: 900 }, reducedMotion: 'reduce' });
const errors = [];
p.on('pageerror', (e) => errors.push(String(e)));
try {
  const base = process.env.DD_ORIGIN;
  await p.goto(base);
  await p.getByRole('heading', { name: 'Research brief' }).waitFor();
  await p.locator('#company').fill('Example Research');
  await p.locator('#dd-message').fill('CUSTOM EMPHASIS: prioritize verified customers');
  await p.getByRole('button', { name: 'Add to brief' }).click();
  await p.locator('.dd-bubble').waitFor();
  await p.locator('#dd-message').fill('Include commercial limitations.');
  await p
    .locator('#website')
    .fill('example.com')
    .catch(async () => {
      await p.locator('summary').filter({ hasText: 'Optional research scope' }).click();
      await p.locator('#website').fill('example.com');
    });
  await p.locator('#runner-limits summary').click();
  await p.locator('#dd-search').fill('1');
  await p.locator('#usage').check();
  await p.screenshot({ path: 'qa/deepdive-home.png', fullPage: true });
  const r = p.waitForResponse((r) => r.url().endsWith('/api/runs') && r.request().method() === 'POST');
  await p.getByRole('button', { name: 'Run research', exact: true }).click();
  const rr = await r;
  const job = await rr.json();
  if (rr.status() !== 202) throw Error(JSON.stringify(job));
  if (!job.research_brief.includes('CUSTOM EMPHASIS') || !job.research_brief.includes('commercial limitations'))
    throw Error('brief not submitted');
  await p.getByRole('heading', { name: 'Example Research', exact: true }).waitFor({ timeout: 20000 });
  await p.locator('#report:not([hidden])').waitFor({ timeout: 20000 });
  if (!(await p.getByText('Requested research brief', { exact: true }).count()))
    throw Error('brief missing from report');
  await p.screenshot({ path: 'qa/deepdive-report.png', fullPage: false });
  const print = await p.evaluate(() => window.DeepDiveGuesstimatePrint?.nativeSnapshot(true));
  if (!print) throw Error('Missing native PDF snapshot');
  await p.pdf({ path: 'qa/Synthetic-DeepDive.pdf', format: 'A4', printBackground: true });
  await p.getByRole('button', { name: 'Reports', exact: true }).click();
  await p.getByRole('button', { name: 'View report', exact: true }).waitFor();
  await p.getByRole('button', { name: 'Research', exact: true }).click();
  for (const width of [420, 768, 1280]) {
    await p.setViewportSize({ width, height: 900 });
    await p.waitForTimeout(100);
    const overflow = await p.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1);
    if (overflow) throw Error('Overflow ' + width);
  }
  if (errors.length) throw Error(errors.join('\n'));
  console.log(
    'PASS browser: research chat, second unsent message included, explicit budget consent, real local report, native snapshot, PDF, saved report, widths 420/768/1280, zero runtime errors.',
  );
} finally {
  await b.close();
}
