import { createServer as vite } from 'vite';
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';

const python = process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python';
const api = spawn(existsSync(python) ? python : 'python', ['-m', 'apps.api'], { stdio: 'inherit' });
api.on('exit', code => process.exit(code ?? 1));
process.on('exit', () => api.kill());
for (let attempt = 0; attempt < 100; attempt++) {
  try {
    const res = await fetch('http://127.0.0.1:8787/api/projects', { signal: AbortSignal.timeout(1000) });
    if (res.ok) break;
  } catch {}
  if (attempt === 99) throw Error('API startup timed out');
  await new Promise(resolve => setTimeout(resolve, 200));
}
const web = await vite({ root: 'apps/web', server: { host: '127.0.0.1', port: 5173, strictPort: true } });
await web.listen();
web.printUrls();
