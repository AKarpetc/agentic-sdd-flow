import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { buildE2e, openPage, visible } from './e2e-helpers.mjs';

let env;
before(async () => { env = await buildE2e(); });
after(async () => { await env?.close(); });

const T = { timeout: 60000 };
const ARCH = 'figure[data-diagram-id="arch"]';
const node = (page, key) => visible(page, ARCH, `data-node="${key}"`);
const crumbs = (page) => page.locator(`${ARCH} .drill-crumbs`);
const stageHas = (page, key) => page.locator(`${ARCH} .diagram-stage [data-node="${key}"]:visible`).count();

test('clicking a node with open drills into its diagram and back pops it', T, async () => {
  const { page, errors } = await openPage(env);
  await node(page, 'HW').click();
  assert.equal(await stageHas(page, 'P'), 1);
  assert.equal(await crumbs(page).isVisible(), true);
  assert.match(await crumbs(page).innerText(), /Архитектура\s*›\s*Воркер холдера/);
  assert.equal(await page.evaluate(() => location.hash), '#drill=arch/hw-components');
  await page.goBack();
  await page.waitForFunction(() => location.hash === '');
  assert.equal(await stageHas(page, 'HW'), 1);
  assert.equal(await crumbs(page).isVisible(), false);
  assert.deepEqual(errors, []);
});

test('a node with tabs opens the panel; a diagram tab holds an SVG; Esc closes it', T, async () => {
  const { page } = await openPage(env, { hash: '#drill=arch/hw-components' });
  await node(page, 'P').click();
  const panel = page.locator(`${ARCH} .drill-panel`);
  assert.equal(await panel.isVisible(), true);
  assert.deepEqual(await panel.locator('[role="tab"]').allInnerTexts(), ['Псевдокод', 'Код', 'Алгоритм']);
  assert.match(await panel.innerText(), /Собрать/);
  await panel.getByRole('tab', { name: 'Код', exact: true }).click();
  assert.match(await panel.innerText(), /Worker/);
  await panel.getByRole('tab', { name: 'Алгоритм', exact: true }).click();
  assert.equal(await panel.locator('svg [data-node="R"]:visible').count(), 1);
  await page.keyboard.press('Escape');
  assert.equal(await panel.isVisible(), false);
});

test('the panel overlays the diagram without resizing or rescaling it', T, async () => {
  const { page } = await openPage(env, { hash: '#drill=arch/hw-components' });
  const stage = page.locator(`${ARCH} .diagram-body > .diagram-stage`);
  const svgBox = () => page.locator(`${ARCH} .diagram-body > .diagram-stage svg:visible`).first()
    .evaluate((svg) => { const r = svg.getBoundingClientRect(); const v = svg.querySelector('.svg-pan-zoom_viewport'); return { w: r.width, h: r.height, t: v && v.getAttribute('transform') }; });
  const before = { stage: await stage.boundingBox(), svg: await svgBox() };
  await node(page, 'P').click();
  const panel = page.locator(`${ARCH} .drill-panel`);
  assert.equal(await panel.isVisible(), true);
  const panelBox = await panel.boundingBox();
  assert.deepEqual(await stage.boundingBox(), before.stage);
  assert.deepEqual(await svgBox(), before.svg);
  assert.ok(panelBox.x > before.stage.x && panelBox.x < before.stage.x + before.stage.width);
  await page.keyboard.press('Escape');
  assert.deepEqual(await svgBox(), before.svg);
});

test('the expand button of a panel diagram drills into it', T, async () => {
  const { page } = await openPage(env, { hash: '#drill=arch/hw-components' });
  await node(page, 'P').click();
  const panel = page.locator(`${ARCH} .drill-panel`);
  await panel.getByRole('tab', { name: 'Алгоритм', exact: true }).click();
  await panel.locator('[data-action="expand"]').click();
  assert.equal(await page.evaluate(() => location.hash), '#drill=arch/hw-components/hw-algo');
  assert.equal(await stageHas(page, 'R'), 1);
});

for (const way of ['crumbs', 'browser back']) {
  test(`going back by ${way} restores the panel, its tab, pan and zoom of the level`, T, async () => {
    const { page, errors } = await openPage(env, { hash: '#drill=arch/hw-components' });
    const viewport = () => page.locator(`${ARCH} .diagram-body > .diagram-stage svg:visible .svg-pan-zoom_viewport`).first().getAttribute('transform');
    await page.locator(`${ARCH} [data-action="zoom-in"]`).click();
    await node(page, 'P').click();
    const panel = page.locator(`${ARCH} .drill-panel`);
    await panel.getByRole('tab', { name: 'Алгоритм', exact: true }).click();
    const before = await viewport();
    await panel.locator('[data-action="expand"]').click();
    assert.equal(await stageHas(page, 'R'), 1);
    if (way === 'crumbs') await crumbs(page).getByRole('button', { name: 'Воркер холдера' }).click();
    else await page.goBack();
    await page.waitForFunction(() => location.hash === '#drill=arch/hw-components');
    assert.equal(await stageHas(page, 'P'), 1);
    assert.equal(await panel.isVisible(), true);
    assert.equal(await panel.getByRole('tab', { selected: true }).innerText(), 'Алгоритм');
    await page.waitForFunction(([sel, want]) => document.querySelector(sel)?.getAttribute('transform') === want,
      [`${ARCH} .diagram-body > .diagram-stage > div:not([hidden]) svg .svg-pan-zoom_viewport`, before], { timeout: 2000 })
      .catch(() => {});
    assert.equal(await viewport(), before);
    assert.deepEqual(errors, []);
  });
}

test('the hash restores a level on load', T, async () => {
  const { page } = await openPage(env, { hash: '#drill=arch/hw-components' });
  assert.equal(await stageHas(page, 'P'), 1);
});

test('drilling twice leaves no duplicate prefixed ids', T, async () => {
  const { page } = await openPage(env);
  await node(page, 'HW').click();
  await page.goBack();
  await page.waitForFunction(() => location.hash === '');
  await node(page, 'HW').click();
  const dupes = await page.evaluate(() => {
    const roots = [...document.querySelectorAll('svg[id]')].map((s) => s.id);
    const seen = new Map();
    for (const el of document.querySelectorAll('[id]')) {
      if (!roots.some((r) => el.id === r || el.id.startsWith(r + '-'))) continue;
      seen.set(el.id, (seen.get(el.id) ?? 0) + 1);
    }
    return [...seen].filter(([, n]) => n > 1).map(([id]) => id);
  });
  assert.deepEqual(dupes, []);
});

test('dragging a node pans and does not drill', T, async () => {
  const { page } = await openPage(env);
  const box = await node(page, 'HW').boundingBox();
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2 + 40, box.y + box.height / 2, { steps: 5 });
  await page.mouse.up();
  assert.equal(await page.evaluate(() => location.hash), '');
  assert.equal(await stageHas(page, 'HW'), 1);
});

test('a hint shows on hover', T, async () => {
  const { page } = await openPage(env);
  await node(page, 'I').hover();
  const hint = page.locator('.drill-hint');
  assert.equal(await hint.isVisible(), true);
  assert.equal(await hint.innerText(), 'Переводит сигнал в ключи работы');
  assert.equal(await page.locator(`${ARCH} .diagram-stage [data-node="HW"].is-drillable:visible`).count(), 1);
});

test('a theme switch keeps the level, the open panel and clickable nodes', T, async () => {
  const { page } = await openPage(env, { hash: '#drill=arch/hw-components' });
  await node(page, 'P').click();
  await page.click('.theme-button');
  await page.click('.theme-button');
  assert.equal(await page.locator(`${ARCH} .drill-panel`).isVisible(), true);
  assert.equal(await stageHas(page, 'P'), 1);
  await page.keyboard.press('Escape');
  await node(page, 'P').click();
  assert.equal(await page.locator(`${ARCH} .drill-panel`).isVisible(), true);
});

test('a stale hash opens the deepest valid level without an error', T, async () => {
  const gone = await openPage(env, { hash: '#drill=arch/gone' });
  assert.equal(await stageHas(gone.page, 'HW'), 1);
  assert.deepEqual(gone.errors, []);
  const step = await openPage(env, { hash: '#drill=arch/hw-components&step=99' });
  assert.equal(await stageHas(step.page, 'P'), 1);
  assert.deepEqual(step.errors, []);
});

test('a hash naming a drill-only diagram opens it as the root', T, async () => {
  const { page } = await openPage(env, { hash: '#drill=hw-algo' });
  assert.equal(await page.locator('figure[data-diagram-id="hw-algo"]').isVisible(), true);
  assert.equal(await visible(page, 'figure[data-diagram-id="hw-algo"]', 'data-node="R"').count(), 1);
});

test('on a narrow screen the panel sits below the stage', T, async () => {
  const { page } = await openPage(env, { hash: '#drill=arch/hw-components', viewport: { width: 600, height: 900 } });
  await node(page, 'P').click();
  const panel = await page.locator(`${ARCH} .drill-panel`).boundingBox();
  const stage = await page.locator(`${ARCH} .diagram-stage`).boundingBox();
  assert.ok(panel.y >= stage.y + stage.height - 1, `panel ${panel.y} stage ${stage.y}+${stage.height}`);
});

test('fullscreen keeps the panel; Esc closes the panel first, then fullscreen', T, async () => {
  const { page } = await openPage(env, { hash: '#drill=arch/hw-components' });
  await node(page, 'P').click();
  await page.click(`${ARCH} [data-action="fullscreen"]`);
  assert.equal(await page.locator(`${ARCH}.is-fullscreen .drill-panel`).isVisible(), true);
  await page.keyboard.press('Escape');
  assert.equal(await page.locator(`${ARCH} .drill-panel`).isVisible(), false);
  assert.equal(await page.locator(`${ARCH}.is-fullscreen`).count(), 1);
  await page.keyboard.press('Escape');
  assert.equal(await page.locator(`${ARCH}.is-fullscreen`).count(), 0);
});

test('a downloaded SVG carries the kind colours of the current theme', T, async () => {
  const { page } = await openPage(env);
  const text = await page.evaluate(async () => {
    let blob = null;
    const original = URL.createObjectURL;
    URL.createObjectURL = (b) => { blob = b; return 'blob:x'; };
    document.querySelector('figure[data-diagram-id="arch"] [data-action="download"]').click();
    URL.createObjectURL = original;
    return blob ? await blob.text() : '';
  });
  assert.match(text, /^<svg[^>]*><style>/);
  assert.ok(text.includes('#d3e3fd'), 'service fill resolved');
  assert.doesNotMatch(text, /var\(--kind/);
});

test('the legend follows the level on stage', T, async () => {
  const { page } = await openPage(env);
  const kinds = () => page.locator(`${ARCH} > .diagram-legend [data-kind]`).evaluateAll((els) => els.map((e) => e.getAttribute('data-kind')));
  const root = await kinds();
  assert.ok(root.includes('service') && root.includes('store'));
  await node(page, 'HW').click();
  assert.deepEqual(await kinds(), ['component']);
  await page.goBack();
  await page.waitForFunction(() => location.hash === '');
  assert.deepEqual(await kinds(), root);
});

test('line numbers of a code tab line up with the code', T, async () => {
  const { page } = await openPage(env, { hash: '#drill=arch/hw-components' });
  await node(page, 'P').click();
  await page.locator(`${ARCH} .drill-panel`).getByRole('tab', { name: 'Код', exact: true }).click();
  const metrics = await page.evaluate((sel) => {
    const pre = document.querySelector(`${sel} .drill-panel .tab-code`);
    const style = (el) => { const s = getComputedStyle(el); return [s.fontSize, s.lineHeight, s.paddingTop]; };
    return { numbers: style(pre.querySelector('.line-numbers')), code: style(pre.querySelector('code')) };
  }, ARCH);
  assert.deepEqual(metrics.numbers, metrics.code);
});

test('drilling into the root diagram again shows the root, not the level on stage', T, async () => {
  const { page } = await openPage(env);
  await node(page, 'HW').click();
  await node(page, 'Q').click();
  assert.equal(await page.evaluate(() => location.hash), '#drill=arch/hw-components/arch');
  assert.equal(await stageHas(page, 'HW'), 1);
  assert.equal(await stageHas(page, 'Q'), 0);
});

test('a download after drilling in and back carries no hit areas', T, async () => {
  const { page } = await openPage(env);
  await node(page, 'HW').click();
  await page.goBack();
  await page.waitForFunction(() => location.hash === '');
  const text = await page.evaluate(async () => {
    let blob = null;
    const original = URL.createObjectURL;
    URL.createObjectURL = (b) => { blob = b; return 'blob:x'; };
    document.querySelector('figure[data-diagram-id="arch"] [data-action="download"]').click();
    URL.createObjectURL = original;
    return blob ? await blob.text() : '';
  });
  assert.ok(text.startsWith('<svg'));
  assert.doesNotMatch(text, /edge-hit|data-hits/);
});

test('a malformed escape in the hash opens the root without an error', T, async () => {
  const { page, errors } = await openPage(env, { hash: '#drill=arch/%E0%A4%A' });
  assert.equal(await stageHas(page, 'HW'), 1);
  assert.deepEqual(errors, []);
});

test('following an anchor link keeps the level on stage', T, async () => {
  const { page } = await openPage(env, { hash: '#drill=arch/hw-components' });
  await page.evaluate(() => { location.hash = '#e2e'; });
  await page.waitForFunction(() => location.hash === '#e2e');
  assert.equal(await stageHas(page, 'P'), 1);
  assert.equal(await crumbs(page).isVisible(), true);
});
