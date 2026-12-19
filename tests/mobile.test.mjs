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
  for (const tab of ['题库', '复习', '审核', '统计', '练习']) {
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

  // 退出失败（B4）：网络失败时提示会话可能仍有效，刷新后仍保持原账号登录
  await page.route('**/api/auth/logout', route => route.abort('failed'));
  await page.getByLabel('账号与会话').click();
  await page.getByRole('menuitem', { name: '退出登录' }).click();
  await page.getByText(/退出登录失败，当前会话可能仍然有效/).waitFor();
  await page.getByRole('button', { name: '重试退出' }).waitFor();
  await page.unroute('**/api/auth/logout');
  await page.reload();
  await page.locator('.hero-banner').getByText('系统架构设计师').waitFor();
  const stillAliceSummary = await page.locator('.hero-banner').innerText();
  assert.match(stillAliceSummary, /错题\s*1.*收藏\s*1/s);

  // 正常退出并注册第二个账号，验证跨账号进度完全隔离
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

  // 练习中会话过期（B3）：提交答案收到 401 后优雅回退登录页并可重新登录
  await click('继续练习');
  await page.route('**/answer', route =>
    route.fulfill({
      status: 401,
      contentType: 'application/json',
      body: JSON.stringify({ error: '登录状态已过期，请重新登录' }),
    }),
  );
  await page.locator('input').first().fill('持久性');
  await click('提交答案');
  await page.getByText('登录状态已过期，请重新登录').waitFor();
  await page.getByText('独立账号，进度隔离').waitFor();
  await page.unroute('**/answer');

  // 跨账号切换迟到真实 401 响应与 Cookie 隔离防护（B3）
  const stale401 = await fetch(`${process.env.TEST_API}/api/projects`, {
    headers: { cookie: 'zhijing_session=expired_alice_token' },
  });
  assert.equal(stale401.status, 401);
  assert.equal(stale401.headers.get('set-cookie'), null, '普通 401 不得下发删除 Cookie 响应头');
  const stale401Body = await stale401.text();

  let releaseStaleProjects;
  const staleProjectsBlocked = new Promise(resolve => {
    releaseStaleProjects = resolve;
  });
  let interceptedAlice = false;
  await page.route('**/api/projects', async route => {
    if (!interceptedAlice) {
      interceptedAlice = true;
      await staleProjectsBlocked;
      try {
        await route.fulfill({
          status: stale401.status,
          headers: Object.fromEntries(stale401.headers.entries()),
          body: stale401Body,
        });
      } catch {
        // Request was already aborted by AbortController on account switch
      }
      return;
    }
    await route.continue();
  });

  // 登录甲账号触发被挂起的 /api/projects，在返回前退出甲并登录乙
  await page.locator('input[name="username"]').fill('mobile_alice');
  await page.locator('input[name="password"]').fill('password123');
  await page.getByRole('button', { name: '登录' }).click();
  await page.getByLabel('账号与会话').waitFor();
  await page.getByLabel('账号与会话').click();
  await page.getByRole('menuitem', { name: '退出登录' }).click();
  await page.getByText('独立账号，进度隔离').waitFor();
  await page.locator('input[name="username"]').fill('mobile_bob');
  await page.locator('input[name="password"]').fill('password123');
  await page.getByRole('button', { name: '登录' }).click();
  await page.locator('.hero-banner').getByText('系统架构设计师').waitFor();

  // 释放甲账号迟到的真实 401 响应，随后刷新页面核实乙账号 Cookie、/api/auth/me 与进度完好
  releaseStaleProjects();
  await page.waitForTimeout(150);
  await page.unroute('**/api/projects');
  await page.reload();
  await page.locator('.account-name').getByText('乙同学').waitFor();
  const meAfterStale = await page.evaluate(async () => {
    const res = await fetch('/api/auth/me', { credentials: 'same-origin' });
    return { status: res.status, body: await res.json() };
  });
  assert.equal(meAfterStale.status, 200);
  assert.equal(meAfterStale.body.user.username, 'mobile_bob');
  const bobAfterStale = await page.locator('.hero-banner').innerText();
  assert.match(bobAfterStale, /已完成\s*0\s*\/\s*12.*错题\s*0.*收藏\s*0/s);

  // P3-2 审核工作台端到端流程：建个人项目 -> 录原文 -> 规则抽题 -> 审核发布 -> 进入练习作答并核对原文
  await page.locator('nav').getByText('审核', { exact: true }).click();
  await fits();
  await page.locator('input[name="newProjectTitle"]').fill('合成法规自测');
  await page.getByRole('button', { name: '新建项目' }).click();
  await page.getByText('已创建个人项目「合成法规自测」').waitFor();
  // P3-3 资料上传解析端到端验证：上传合成 Markdown 并检查解析状态卡片与 320px/390px 布局
  await page.getByLabel('上传学习资料文件').setInputFiles({
    name: 'synthetic_guide.md',
    mimeType: 'text/markdown',
    buffer: Buffer.from('# 上传章节\n本测试资料用于验证【本地解析】链路。\n', 'utf-8'),
  });
  await page.getByText('synthetic_guide.md', { exact: true }).waitFor();
  await page.getByText('解析成功').first().waitFor();
  await fits();
  await page.locator('input[name="chapterTitle"]').fill('期限规则');
  await page.locator('textarea[name="passageContent"]').fill('😀普通申请应在收到通知后7日内提交。');
  await page.getByRole('button', { name: '保存原文片段' }).click();
  // 手工圈选含 emoji 前缀的原文，验证 Unicode 码点偏移精确回读“普通申请”而非偏移错位
  await page.locator('input[name="manualKeypoint"]').fill('适用对象');
  await page.locator('input[name="manualAnswerText"]').fill('普通申请');
  await page.getByRole('button', { name: '生成并提交待审核' }).click();
  const reviewQueue = page.getByRole('region', { name: '审核队列' });
  await reviewQueue.locator('.studio-highlight').getByText('普通申请', { exact: true }).waitFor();
  await page.getByRole('button', { name: '规则抽取候选' }).first().click();
  await reviewQueue.locator('.studio-item', { has: page.locator('.studio-highlight', { hasText: '7日' }) }).getByRole('button', { name: '通过发布' }).click();
  await page.getByRole('button', { name: /去练习\s*\(1\)/ }).click();
  await page.locator('.hero-banner').getByText('合成法规自测').waitFor();
  await page.locator('.demo-badge').getByText('个人项目').waitFor();
  await fits();
  await click('继续练习');
  await page.locator('input').first().fill('7日');
  await click('提交答案');
  await page.getByText('回答正确').waitFor();
  await click('查看原文');
  await page.locator('.source-panel').getByText(/收到通知后7日内提交/).waitFor();

  await click('返回');
  await click('开始模拟考试');
  const exam = page.getByRole('region', { name: '考试与自定义组卷' });
  await exam.getByPlaceholder('输入答案…').fill('7日');
  await fits();
  await click('交卷');
  await click('确认交卷');
  await exam.getByText('模拟考试成绩').waitFor();
  await fits();
  await page.locator('nav').getByText('统计').click();
  await page.getByText('每日趋势', { exact: true }).waitFor();
  await fits();
  await page.locator('nav').getByText('审核').click();
  await page.getByText('项目设置', { exact: true }).click();
  await page.getByText('题库维护', { exact: true }).click();
  await page.getByText('模型配置', { exact: true }).click();
  const personal = page.locator('.mp-subcard').filter({hasText:'账号级个人密钥'}).first();
  await personal.getByText('个人模型',{exact:true}).click();
  await personal.getByPlaceholder('模型名',{exact:true}).fill('synthetic-account');
  await personal.getByPlaceholder(/API Key/).fill('synthetic-account-token');
  await personal.locator('.pm-form button[type=submit]').click();
  await personal.getByText('生成模型已保存').waitFor();
  assert.equal(await personal.getByPlaceholder(/API Key/).inputValue(), '');
  await page.getByText('导出全部 JSON', { exact: true }).waitFor();
  await fits();
  // A corrected question leaves the due queue, but its original mistake remains.
  await page.locator('nav').getByText('练习', { exact: true }).click();
  await click('继续练习');
  await page.locator('input').first().fill('9日');
  await click('提交答案');
  await click('查看原文');
  await click('返回');
  await page.locator('nav').getByText('复习', { exact: true }).click();
  const spaced = page.getByRole('region', { name: '间隔复习' });
  await spaced.getByText('错题历史', { exact: true }).click();
  await spaced.getByText('9日', { exact: true }).waitFor();
  await fits();
  await spaced.getByRole('button', { name: /开始到期复习/ }).click();
  await page.locator('input').first().fill('7日');
  await click('提交答案');
  await page.getByText('回答正确').waitFor();
  await click('返回');
  await spaced.getByText('今日已清').waitFor();
  await spaced.getByText('复习计划', { exact: true }).click();
  await spaced.getByText('连对 1 次').waitFor();
  await spaced.getByText('错题历史', { exact: true }).click();
  await spaced.getByText('9日', { exact: true }).waitFor();
  await fits();
  await page.locator('nav').getByText('练习', {exact:true}).click();
  const home = page.getByRole('region', {name:'我的学习项目'});
  await home.locator('input').fill('记忆项目');
  await home.getByRole('button',{name:'新建',exact:true}).click();
  await page.getByText('个人模型',{exact:true}).click();
  await page.getByPlaceholder('模型名',{exact:true}).fill('synthetic-model');
  await page.getByPlaceholder(/API Key/).fill('synthetic-key');
  await page.locator('.pm-form button[type=submit]').click();
  await page.getByText('生成模型已保存').waitFor();
  await fits();
  await page.getByLabel('上传学习资料文件').setInputFiles({
    name: 'exam.txt', mimeType: 'text/plain',
    buffer: Buffer.from('试题一（10分）\n植物实验背景。\n【问题1】（10分）\n请写出光合作用的主要场所。\n【参考答案】\n【问题1】（10分）\n叶绿体。'),
  });
  await page.getByText('分类：含答案试卷', {exact:true}).waitFor();
  await fits();
  const imported = page.waitForResponse(r => r.request().method() === 'POST' && r.url().includes('/exam?version=1'));
  await page.getByRole('button', {name:/确认导入/}).click();
  assert.deepEqual(await (await imported).json(), {count:1});
  await page.getByText(/已从「exam.txt」导入|已确认导入 1 道题目|该版本已经导入/).first().waitFor();
  await fits();
  assert.deepEqual(errors, []);
});
