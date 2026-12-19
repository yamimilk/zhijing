import test from 'node:test';
import assert from 'node:assert/strict';
import { chromium } from 'playwright-core';
import { createServer as vite } from 'vite';
test('AI 外发确认及拒绝提示', async t => {
  const web = await vite({
    root: 'apps/web',
    server: { host: '127.0.0.1', port: 0,
      proxy: { '/api': { target: process.env.TEST_API } } }
  });
  t.after(() => web.close());
  await web.listen();
  const browser = await chromium.launch({
    executablePath: process.env.BROWSER_PATH || (process.platform === 'win32'
      ? 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
      : '/usr/bin/google-chrome')
  });
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
  const errors = [];
  page.on('pageerror', err => errors.push(err.message));
  page.on('requestfailed', r => { if (r.resourceType() === 'image') errors.push(r.url()); });
  page.setDefaultTimeout(10000);
  const fits = async () => {
    for (const width of [320, 390]) {
      await page.setViewportSize({ width, height: 844 });
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    }
  };
  const api = page.context().request;
  const post = async (path, data) => {
    const res = await api.post(new URL('/api/' + path, web.resolvedUrls.local[0]).href, { data });
    assert.ok(res.ok(), await res.text());
    return res.json();
  };
  let host = 'model-a.invalid';
  let configured = false;
  const confirmations = [];
  const requests = [];
  let accept = false;
  page.on('dialog', async dialog => {
    confirmations.push(dialog.message());
    if (accept) await dialog.accept();
    else await dialog.dismiss();
  });
  await page.route('**/llm/status*', route => route.fulfill({ json: {
    model: 'test', host, configured, reason: configured ? null : '模拟未配置'
  }}));
  let release;
  const gate = new Promise(resolve => { release = resolve; });
  await page.route('**/passages/*/generate', async route => {
    requests.push(route.request().postDataJSON().confirmedHost);
    if (requests.length === 1) await gate;
    if (requests.length === 2) {
      host = 'model-b.invalid';
      return route.fulfill({status: 409, json: {error: '接收方已变更，请重新确认'}});
    }
    if (requests.length === 3) return route.fulfill({status: 502, json: {error: '模拟模型异常'}});
    await route.fulfill({json: {
      created: [], rejected: [{answer: '虚构', reason: '原文无法定位'}],
      model: 'test', skipped: 1, gapReason: null
    }});
  });
  const open = async () => {
    await page.goto(web.resolvedUrls.local[0]);
    await page.locator('nav').getByText('审核', {exact: true}).click();
    await page.getByText('AI 生成', {exact: true}).first().waitFor();
  };
  const account = async username => {
    await post('auth/register', {username, password: 'password123'});
    const {id} = await post('workspace/projects', {title: '合成项目'});
    await post('workspace/projects/' + id + '/passages', {chapterTitle:'演示',content:'合成资料用于测试确认对话框。'});
    await open();
  };
  const button = page.getByRole('button', {name:'AI 生成', exact:true});
  await account('ai_first');
  await page.getByText(/AI 生成已禁用/).waitFor();
  assert.ok(await button.isDisabled());
  await fits();
  configured = true;
  await open();
  await button.click();
  assert.equal(requests.length, 0);
  accept = true;
  await button.click();
  const busy = page.locator('button[aria-busy="true"]').first();
  await busy.waitFor();
  assert.ok(await busy.isDisabled());
  release();
  await page.getByText(/原文无法定位/).waitFor();
  await fits();
  await button.click();
  await page.getByText('模拟模型异常').first().waitFor();
  assert.deepEqual(requests, ['model-a.invalid', 'model-a.invalid', 'model-b.invalid']);
  assert.equal(confirmations.length, 3);
  assert.match(confirmations[2], /model-b\.invalid/);
  await page.context().clearCookies();
  await account('ai_second');
  await button.click();
  await page.getByText(/原文无法定位/).waitFor();
  assert.equal(confirmations.length, 4);
  assert.deepEqual(errors, []);
});
