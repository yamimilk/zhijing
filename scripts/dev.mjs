import { createServer as vite } from 'vite';
import { createServer } from '../apps/api/server.mjs';
import { join } from 'node:path';
import { homedir } from 'node:os';
import { mkdirSync } from 'node:fs';
import { once } from 'node:events';

const dir = join(homedir(), '.zhijing');
mkdirSync(dir, { recursive: true });
const api = createServer(join(dir, 'demo-v1.sqlite'));
api.listen(8787, '127.0.0.1');
await once(api, 'listening');
try {
  const web = await vite({ root: 'apps/web', server: { host: '127.0.0.1', port: 5173, strictPort: true } });
  await web.listen();
  web.printUrls();
} catch (error) {
  api.close();
  throw error;
}
