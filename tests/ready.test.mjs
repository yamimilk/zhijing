import test from 'node:test';
import assert from 'node:assert/strict';
import { apiReady } from '../scripts/ready.mjs';

test('无需登录即可探测，拒绝错误服务或未就绪状态', async () => {
  const paths = { '/api/auth/me': { get: {} }, '/api/projects': { get: {} } };
  const calls = [];
  const mock = async url => {
    calls.push(url);
    return url.endsWith('/openapi.json') ? Response.json({ paths }) : new Response(null, { status: 401 });
  };
  assert.equal(await apiReady(mock), true);
  assert.deepEqual(calls, ['http://127.0.0.1:8787/openapi.json']);
  assert.equal(await apiReady(async () => Response.json({ paths: {} })), false);
  assert.equal(await apiReady(async () => Response.json({ paths }, { status: 503 })), false);
});
