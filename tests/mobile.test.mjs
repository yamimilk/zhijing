import test from 'node:test';
import assert from 'node:assert/strict';
import { chromium } from 'playwright-core';
import { createServer as vite } from 'vite';
test('移动版联调', async t => {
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
  await page.goto(web.resolvedUrls.local[0]);
  await page.getByText('独立账号，进度隔离').waitFor();
  await fits();

  // 注册第一个账号
  await page.getByRole('tab', { name: '注册账号' }).click();
  await page.locator('input[name="username"]').fill('mobile_alice');
  await page.locator('input[name="displayName"]').fill('甲同学');
  await page.locator('input[name="password"]').fill('password123');
  await page.locator('input[name="confirmPassword"]').fill('password123');
  await page.getByRole('button', { name: '创建账号并进入' }).click();

  await page.getByText('系统架构设计师').first().waitFor();
  await fits();
  const click = text => page.getByText(text, { exact: true }).first().click();
  if (process.env.PREVIEW) await page.screenshot({ path: '.preview/web.png' });
  for (const tab of ['题库', '复习', '统计', '练习']) {
    await page.locator('nav').getByText(tab, { exact: true }).click();
    await fits();
  }
  await click('继续练习');
  await page.getByLabel('收藏本题').click();
  await page.getByLabel('取消收藏').first().waitFor();
  await click('不会，看答案');
  await click('查看原文');
  await page.locator('.source-panel').getByText(/持久性/).waitFor();
  await fits();
  await page.reload();
  await page.getByText('系统架构设计师').first().waitFor();
  await click('继续练习');
  await page.locator('input').first().fill('主键');
  await click('提交答案');
  await click('查看原文');
  await page.locator('.source-panel').getByText(/主键/).waitFor();
  assert.equal(await page.getByRole('button', { name: '上一题' }).isDisabled(), true);
  await click('返回');
  for (const title of ['咖啡入门', '系统架构设计师']) {
    await page.getByLabel('切换刷题项目').click();
    await page.locator('.project-menu').getByText(title).first().click();
    await page.locator('.hero-banner').getByText(title).waitFor();
    await fits();
    const summary = await page.locator('.hero-banner').innerText();
    assert.match(summary, title === '咖啡入门' ? /错题\s*0.*收藏\s*0/s : /错题\s*1.*收藏\s*1/s);
  }

  // 退出并注册第二个账号，验证跨账号进度完全隔离
  await page.getByLabel('账号与会话').click();
  await page.getByRole('menuitem', { name: '退出登录' }).click();
  await page.getByText('独立账号，进度隔离').waitFor();
  await page.getByRole('tab', { name: '注册账号' }).click();
  await page.locator('input[name="username"]').fill('mobile_bob');
  await page.locator('input[name="displayName"]').fill('乙同学');
  await page.locator('input[name="password"]').fill('password123');
  await page.locator('input[name="confirmPassword"]').fill('password123');
  await page.getByRole('button', { name: '创建账号并进入' }).click();
  await page.locator('.hero-banner').getByText('系统架构设计师').waitFor();
  await fits();
  const bobSummary = await page.locator('.hero-banner').innerText();
  assert.match(bobSummary, /已完成\s*0\s*\/\s*12.*错题\s*0.*收藏\s*0/s);

  assert.deepEqual(errors, []);
});
