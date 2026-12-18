import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';

const python = process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python';
const child = spawn(existsSync(python) ? python : 'python', ['-m', ...process.argv.slice(2)], {
  stdio: 'inherit'
});
child.on('exit', code => process.exitCode = code ?? 1);
