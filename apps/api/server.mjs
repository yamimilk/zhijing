import { createServer as httpServer } from 'node:http';
import { DatabaseSync } from 'node:sqlite';
import { fileURLToPath } from 'node:url';
import { mkdirSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import demo from './demo.json' with { type: 'json' };

const projects = demo.map(([title, groups], index) => {
  const id = 'p' + index;
  const chapters = groups.map(([title], i) => ({ id: id + 'c' + i, title }));
  const questions = groups.flatMap(([name, , ...rows], i) => rows.map((row, j) => {
    const [before, answer, after] = row.split('|');
    const chapterId = chapters[i].id;
    return { id: chapterId + 'q' + j, chapterId, before, after, answer,
      source: before + answer + after, location: '演示讲义 · ' + name + ' · 第 ' + (j + 1) + ' 段' };
  }));
  return { id, title, chapters, questions };
});

async function body(req) {
  let data = '';
  req.setEncoding('utf8');
  for await (const chunk of req) {
    data += chunk;
    if (data.length > 8192) return null;
  }
  try { return JSON.parse(data); } catch { return null; }
}

export function createServer(filename) {
  const db = new DatabaseSync(filename);
  db.exec('CREATE TABLE IF NOT EXISTS progress (project TEXT, question TEXT, correct INTEGER, star INTEGER DEFAULT 0, PRIMARY KEY(project,question))');
  const get = db.prepare('SELECT * FROM progress WHERE project=? AND question=?');
  const upsert = field => db.prepare('INSERT INTO progress(project,question,' + field +
    ') VALUES(?,?,?) ON CONFLICT(project,question) DO UPDATE SET ' + field + '=excluded.' + field);
  const answer = upsert('correct');
  const star = upsert('star');
  function list(project) {
    return project.questions.map(({ id, chapterId, before, after }) => {
      const record = get.get(project.id, id);
      return { id, chapterId, before, after, done: record?.correct != null,
        wrong: record?.correct === 0, star: !!record?.star };
    });
  }
  const server = httpServer(async (req, res) => {
    function send(value, status = 200) {
      res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
      res.end(JSON.stringify(value));
    }
    const fail = (status, error) => send({ error }, status);
    try {
      const path = req.url.split('?')[0];
      if (path === '/api/projects' && req.method === 'GET') {
        return send(projects.map(p => {
          const rows = list(p);
          const count = key => rows.filter(row => row[key]).length;
          return { id: p.id, title: p.title, total: rows.length,
            done: count('done'), wrong: count('wrong'), star: count('star') };
        }));
      }
      const match = /^\/api\/projects\/([^/]+)(?:\/questions\/([^/]+)\/(answer|star))?$/.exec(path);
      const p = projects.find(p => p.id === match?.[1]);
      if (!p) return fail(404, '项目或路径不存在');
      if (!match[2] && req.method === 'GET') {
        return send({ id: p.id, title: p.title, chapters: p.chapters, questions: list(p) });
      }
      const q = p.questions.find(q => q.id === match[2]);
      if (!q) return fail(404, '题目不存在');
      const isStar = match[3] === 'star';
      if (req.method !== (isStar ? 'PUT' : 'POST')) return fail(405, '请求方法错误');
      if (req.headers['content-type']?.split(';')[0] !== 'application/json') return fail(400, '请提交 JSON');
      const input = await body(req);
      if (isStar) {
        if (typeof input?.star !== 'boolean') return fail(400, '收藏状态无效');
        star.run(p.id, q.id, Number(input.star));
        return send({ star: input.star });
      }
      if (typeof input?.answer !== 'string') return fail(400, '答案格式无效');
      const correct = input.answer.trim() === q.answer;
      answer.run(p.id, q.id, Number(correct));
      send({ correct, answer: q.answer, source: q.source, location: q.location });
    } catch {
      if (!res.destroyed) fail(500, '请求处理失败');
    }
  });
  server.once('close', () => db.close());
  return server;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const dir = join(homedir(), '.zhijing');
  mkdirSync(dir, { recursive: true });
  createServer(join(dir, 'demo-v1.sqlite')).listen(8787, '127.0.0.1', () => console.log('API http://127.0.0.1:8787'));
}
