const { test } = require('node:test');
const assert = require('node:assert/strict');
const { pathToFileURL } = require('node:url');
const { resolve } = require('node:path');
const { chromium } = require('playwright-core');

const executablePath = process.env.BROWSER_PATH || (process.platform === 'win32'
  ? 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
  : '/usr/bin/google-chrome');

for (const [file, width] of [['app/index.html', 320], ['知径.html', 390]]) {
  test(file + ' 流程与项目隔离', async t => {
    const browser = await chromium.launch({ executablePath });
    t.after(() => browser.close());
    const page = await browser.newPage({ viewport: { width, height: 740 } });
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    page.setDefaultTimeout(5000);
    const click = text => page.getByText(text, { exact: true }).click();
    const visible = text => page.getByText(text).first().waitFor();
    await page.goto(pathToFileURL(resolve(file)).href);
    await click('继续练习');
    await page.fill('input', '外键');
    await click('提交答案');
    await visible('与原文不一致');
    await page.locator('summary').click();
    assert.equal(await page.locator('mark').innerText(), '主键');
    await page.reload();
    await click('复习');
    await click('全部重练 · 2 题');
    for (const answer of ['32', '主键']) {
      await page.fill('input', answer);
      await click('提交答案');
      await visible('回答正确');
      await click(answer === '32' ? '下一题' : '查看结果');
    }
    await click('查看错题');
    await visible('这里还没有题目');
    await click('系统架构设计师');
    await click('咖啡入门');
    await click('开始练习');
    await click('不会，看答案');
    await visible('已加入错题本');
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    await page.getByLabel('返回').click();
    await click('咖啡入门');
    await click('系统架构设计师');
    await click('复习');
    await visible('这里还没有题目');
    assert.deepEqual(errors, []);
  });
}
