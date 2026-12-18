import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { once } from 'node:events';
import { createServer } from '../apps/api/server.mjs';

test('收藏和答题状态跨服务重启保留，禁止跨项目写入', async t => {
  const dir = await mkdtemp(join(tmpdir(), 'zhijing-test-'));
  t.after(() => rm(dir, { recursive: true, force: true }));
  for (const first of [true, false]) {
    const server = createServer(join(dir, 'test.sqlite'));
    server.listen(0, '127.0.0.1');
    await once(server, 'listening');
    try {
      const url = 'http://127.0.0.1:' + server.address().port + '/api/projects/';
      const write = (path, data, method = 'POST') => fetch(url + path, {
        method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data)
      });
      if (first) {
        assert.equal((await write('p1/questions/p0c0q0/answer', { answer: '' })).status, 404);
        assert.equal((await write('p0/questions/p0c0q0/star', { star: true }, 'PUT')).status, 200);
        assert.equal((await write('p0/questions/p0c0q0/answer', { answer: '' })).status, 200);
      }
      const { questions } = await (await fetch(url + 'p0')).json();
      assert.equal(questions[0].star, true);
      assert.equal(questions[0].wrong, true);
    } finally {
      server.close();
      await once(server, 'close');
    }
  }
});
