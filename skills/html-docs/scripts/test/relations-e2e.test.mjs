import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { buildE2e, openPage, visible } from './e2e-helpers.mjs';

let env;
before(async () => { env = await buildE2e(); });
after(async () => { await env?.close(); });

const T = { timeout: 60000 };
const ARCH = 'figure[data-diagram-id="arch"]';
const FLOW = 'figure[data-diagram-id="flow"]';
// The element in the theme on screen; edges have zero-height boxes, so :visible does not find them.
const classOf = (page, fig, attr) =>
  page.evaluate(([fig, attr]) => {
    const theme = document.documentElement.getAttribute('data-theme') === 'dark' ? 'theme-dark' : 'theme-light';
    const stage = document.querySelector(`${fig} .diagram-body > .diagram-stage`);
    const el = stage.querySelector(`:scope > .${theme} [${attr}]:not(.edge-hit)`) ?? stage.querySelector(`:scope > .theme-light [${attr}]:not(.edge-hit)`);
    return el ? el.getAttribute('class') : null;
  }, [fig, attr]);

test('hovering a node lights its edges and neighbours and dims the rest', T, async () => {
  const { page } = await openPage(env);
  await visible(page, ARCH, 'data-node="HW"').hover();
  assert.match(await classOf(page, ARCH, 'data-edge="HW->SA"'), /is-lit/);
  assert.match(await classOf(page, ARCH, 'data-node="SA"'), /is-lit/);
  assert.match(await classOf(page, ARCH, 'data-node="EPS"'), /is-dimmed/);
  await page.mouse.move(2, 2);
  assert.doesNotMatch((await classOf(page, ARCH, 'data-node="EPS"')) ?? '', /is-dimmed/);
  assert.doesNotMatch((await classOf(page, ARCH, 'data-node="SA"')) ?? '', /is-lit/);
});

test('an edge shows its hint and opens its tabs', T, async () => {
  const { page } = await openPage(env);
  const edge = page.locator(`${ARCH} .diagram-stage .theme-light .edge-hit[data-edge="HW->SA"]`);
  assert.equal(await edge.count(), 1, 'one wide hit path per edge');
  await edge.hover({ force: true });
  assert.equal(await page.locator('.drill-hint').innerText(), 'gRPC batch, до 500 карточек');
  await edge.click({ force: true });
  const panel = page.locator(`${ARCH} .drill-panel`);
  assert.equal(await panel.isVisible(), true);
  assert.deepEqual(await panel.getByRole('tab').allInnerTexts(), ['Запрос']);
  assert.match(await panel.innerText(), /batch/);
});

test('steps light the step elements, show the text and keep the step in the hash', T, async () => {
  const { page } = await openPage(env);
  const next = page.locator(`${FLOW} [data-action="step-next"]`);
  await next.click();
  await next.click();
  assert.equal(await page.locator(`${FLOW} .step-label`).innerText(), 'шаг 2 из 3');
  assert.match(await classOf(page, FLOW, 'data-message="3"'), /is-lit/);
  assert.match(await classOf(page, FLOW, 'data-message="1"'), /is-dimmed/);
  assert.equal(await page.locator(`${FLOW} .step-text`).innerText(), 'Ответ уходит');
  assert.match(await page.evaluate(() => location.hash), /^#drill=flow&step=2$/);
  await page.locator(`${FLOW} [data-action="step-prev"]`).click();
  assert.equal(await page.locator(`${FLOW} .step-label`).innerText(), 'шаг 1 из 3');
});

test('a step survives a theme switch on the newly visible SVG', T, async () => {
  const { page } = await openPage(env, { hash: '#drill=flow&step=2' });
  assert.equal(await page.locator(`${FLOW} .step-label`).innerText(), 'шаг 2 из 3');
  await page.click('.theme-button');
  assert.equal(await page.locator(`${FLOW} .step-label`).innerText(), 'шаг 2 из 3');
  assert.match(await classOf(page, FLOW, 'data-message="3"'), /is-lit/);
});

test('Esc leaves step mode', T, async () => {
  const { page } = await openPage(env, { hash: '#drill=flow&step=1' });
  await page.keyboard.press('Escape');
  assert.equal(await page.locator(`${FLOW} .step-text`).isVisible(), false);
  assert.doesNotMatch((await classOf(page, FLOW, 'data-message="3"')) ?? '', /is-dimmed/);
  assert.equal(await page.evaluate(() => location.hash), '#drill=flow');
});

test('on a touch screen the first tap lights a node and the second one drills', T, async () => {
  const { page } = await openPage(env, { hasTouch: true });
  const hw = visible(page, ARCH, 'data-node="HW"');
  await hw.tap();
  assert.match(await classOf(page, ARCH, 'data-node="SA"'), /is-lit/);
  assert.equal(await page.evaluate(() => location.hash), '');
  await hw.tap();
  assert.equal(await page.evaluate(() => location.hash), '#drill=arch/hw-components');
});

test('a sequence step lights the participants of its messages', T, async () => {
  const { page } = await openPage(env, { hash: '#drill=flow&step=2' });
  assert.match(await classOf(page, FLOW, 'data-node="S"'), /is-lit/);
  assert.match(await classOf(page, FLOW, 'data-node="W"'), /is-lit/);
});

test('back and forward restore the step in the hash', T, async () => {
  const { page } = await openPage(env, { hash: '#drill=flow&step=1' });
  const label = () => page.locator(`${FLOW} .step-label`).innerText();
  assert.equal(await label(), 'шаг 1 из 3');
  await page.evaluate(() => { location.hash = '#drill=flow&step=3'; });
  await page.waitForFunction(() => location.hash.endsWith('step=3'));
  assert.equal(await label(), 'шаг 3 из 3');
  await page.goBack();
  await page.waitForFunction(() => location.hash.endsWith('step=1'));
  assert.equal(await label(), 'шаг 1 из 3');
  await page.goForward();
  await page.waitForFunction(() => location.hash.endsWith('step=3'));
  assert.equal(await label(), 'шаг 3 из 3');
  assert.equal(await page.locator(`${FLOW} .step-text`).innerText(), 'Повтор');
});

test('back to a hash without a step leaves step mode', T, async () => {
  const { page } = await openPage(env, { hash: '#drill=flow' });
  await page.evaluate(() => { location.hash = '#drill=flow&step=2'; });
  await page.waitForFunction(() => location.hash.endsWith('step=2'));
  assert.equal(await page.locator(`${FLOW} .step-label`).innerText(), 'шаг 2 из 3');
  await page.goBack();
  await page.waitForFunction(() => location.hash === '#drill=flow');
  assert.equal(await page.locator(`${FLOW} .step-text`).isVisible(), false);
});

test('an edge panel is titled with the node labels and scrolls instead of stretching the figure', T, async () => {
  const { page } = await openPage(env);
  const edge = page.locator(`${ARCH} .diagram-stage .theme-light .edge-hit[data-edge="HW->SA"]`);
  await edge.click({ force: true });
  const panel = page.locator(`${ARCH} .drill-panel`);
  assert.equal(await panel.locator('.panel-title').innerText(), 'Воркер холдера → Server');
  assert.notEqual(await panel.evaluate((el) => getComputedStyle(el).maxHeight), 'none');
});
