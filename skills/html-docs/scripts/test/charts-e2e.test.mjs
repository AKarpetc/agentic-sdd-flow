import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { buildE2e, openPage } from './e2e-helpers.mjs';

let env;
before(async () => { env = await buildE2e(); });
after(async () => { await env?.close(); });

const T = { timeout: 60000 };
const CAP = 'figure[data-chart-id="cap"]';

test('the annotation plugin is registered and the chart carries its config', T, async () => {
  const { page, errors } = await openPage(env);
  const r = await page.evaluate((sel) => {
    const chart = Chart.getChart(document.querySelector(`${sel} canvas`));
    return { annotation: Boolean(chart.config.options.plugins.annotation), registered: Boolean(Chart.registry.plugins.get('annotation')) };
  }, CAP);
  assert.deepEqual(r, { annotation: true, registered: true });
  assert.deepEqual(errors, []);
});

test('clicking a bar opens its rows in the panel', T, async () => {
  const { page } = await openPage(env);
  await page.locator(CAP).scrollIntoViewIfNeeded();
  const point = await page.evaluate((sel) => {
    const canvas = document.querySelector(`${sel} canvas`);
    const bar = Chart.getChart(canvas).getDatasetMeta(0).data[1];
    const box = canvas.getBoundingClientRect();
    return { x: box.left + bar.x, y: box.top + (bar.y + bar.base) / 2 };
  }, CAP);
  await page.mouse.click(point.x, point.y);
  const panel = page.locator(`${CAP} .drill-panel`);
  // Chart.js handles DOM events on the next animation frame.
  await panel.waitFor({ state: 'visible', timeout: 5000 });
  assert.equal(await panel.locator('table tbody tr').count(), 2);
  await page.keyboard.press('Escape');
  assert.equal(await panel.isVisible(), false);
});

test('the reset button undoes a zoom', T, async () => {
  const { page } = await openPage(env);
  const level = await page.evaluate((sel) => {
    const chart = Chart.getChart(document.querySelector(`${sel} canvas`));
    chart.zoom(1.5);
    const zoomed = chart.getZoomLevel();
    document.querySelector(`${sel} [data-action="chart-reset"]`).click();
    return { zoomed, after: chart.getZoomLevel() };
  }, CAP);
  assert.ok(level.zoomed > 1);
  assert.equal(level.after, 1);
});

test('value labels are attached only to charts that ask for them', T, async () => {
  const { page } = await openPage(env);
  const r = await page.evaluate(() => {
    const has = (id) => (Chart.getChart(document.querySelector(`figure[data-chart-id="${id}"] canvas`)).config.plugins || []).includes(ChartDataLabels);
    return { cap: has('cap'), plain: has('plain'), global: Boolean(Chart.registry.plugins.get('datalabels')) };
  });
  assert.deepEqual(r, { cap: true, plain: false, global: false });
  assert.equal(await page.locator('figure[data-chart-id="plain"] [data-action="chart-reset"]').count(), 0);
});

test('a diagram tab in a chart panel has no expand button and raises no error', T, async () => {
  const { page, errors } = await openPage(env);
  await page.locator(CAP).scrollIntoViewIfNeeded();
  const point = await page.evaluate((sel) => {
    const canvas = document.querySelector(`${sel} canvas`);
    const bar = Chart.getChart(canvas).getDatasetMeta(0).data[0];
    const box = canvas.getBoundingClientRect();
    return { x: box.left + bar.x, y: box.top + (bar.y + bar.base) / 2 };
  }, CAP);
  await page.mouse.click(point.x, point.y);
  const panel = page.locator(`${CAP} .drill-panel`);
  await panel.waitFor({ state: 'visible', timeout: 5000 });
  assert.equal(await panel.locator('svg [data-node="R"]').count() > 0, true);
  assert.equal(await panel.locator('[data-action="expand"]').count(), 0);
  assert.deepEqual(errors, []);
});
