import assert from "node:assert/strict";
import { describe, it } from "node:test";
const baseUrl = process.env.TEST_API;
let projectA;
let projectB;
let qA;
let qB;
let sessionCookie = "";

const projectPath = (id) => `/api/projects/${encodeURIComponent(id)}`;
const questionPath = (pid, qid) =>
  `${projectPath(pid)}/questions/${encodeURIComponent(qid)}`;

function extractCookie(res) {
  const raw = res.headers.get("set-cookie");
  if (!raw) return "";
  const match = raw.match(/zhijing_session=([^;]+)/);
  return match ? `zhijing_session=${match[1]}` : "";
}

async function call(path, { method = "GET", json, raw, cookie = sessionCookie } = {}) {
  const headers = {};
  if (cookie) {
    headers.cookie = cookie;
  }
  const init = { method, headers };
  if (raw !== undefined) {
    headers["content-type"] = "application/json";
    init.body = raw;
  } else if (json !== undefined) {
    headers["content-type"] = "application/json";
    init.body = JSON.stringify(json);
  }
  return fetch(`${baseUrl}${path}`, init);
}

const postAnswer = (pid, qid, json) =>
  call(`${questionPath(pid, qid)}/answer`, { method: "POST", json: { answer: json } });
const postAnswerRaw = (pid, qid, raw) =>
  call(`${questionPath(pid, qid)}/answer`, { method: "POST", raw });
const putStar = (pid, qid, json) =>
  call(questionPath(pid, qid) + "/star", { method: "PUT", json });
const putStarRaw = (pid, qid, raw) =>
  call(questionPath(pid, qid) + "/star", { method: "PUT", raw });

async function jsonOf(res) {
  const text = await res.text();
  try {
    return JSON.parse(text);
  } catch {
    assert.fail(`响应不是合法 JSON（HTTP ${res.status}）: ${text.slice(0, 200)}`);
  }
}

async function getProjects() {
  const res = await call("/api/projects");
  assert.equal(res.status, 200);
  const body = await jsonOf(res);
  assert.ok(Array.isArray(body), "GET /api/projects 应返回数组");
  return body;
}

async function getProject(id) {
  const res = await call(projectPath(id));
  assert.equal(res.status, 200);
  const body = await jsonOf(res);
  assert.ok(body && typeof body === "object" && !Array.isArray(body));
  return body;
}

function findRow(rows, id) {
  const row = rows.find((p) => p.id === id);
  assert.ok(row, `项目列表缺少项目 ${id}`);
  return row;
}

function findQuestion(detail, id) {
  const q = detail.questions.find((item) => item.id === id);
  assert.ok(q, `项目 ${detail.id} 缺少题目 ${id}`);
  return q;
}

function assertDetailShape(detail, expectedId) {
  assert.ok(detail && typeof detail === "object" && !Array.isArray(detail));
  assert.equal(typeof detail.id, "string");
  assert.equal(detail.id, expectedId);
  assert.equal(typeof detail.title, "string");
  assert.ok(Array.isArray(detail.chapters), "chapters 应为数组");
  assert.ok(Array.isArray(detail.questions), "questions 应为数组");
  assert.ok(detail.questions.length > 0, "每个合成项目应有题目");

  const chapterIds = new Set();
  for (const chapter of detail.chapters) {
    assert.ok(chapter && typeof chapter === "object" && !Array.isArray(chapter));
    assert.equal(typeof chapter.id, "string");
    assert.ok(chapter.id.length > 0);
    assert.equal(typeof chapter.title, "string");
    assert.ok(!chapterIds.has(chapter.id), "章节 ID 不应重复");
    chapterIds.add(chapter.id);
  }

  const qids = new Set();
  for (const q of detail.questions) {
    assert.ok(q && typeof q === "object" && !Array.isArray(q));
    for (const key of ["id", "chapterId", "before", "after", "done", "wrong", "star"]) {
      assert.ok(key in q, `题目缺少字段 ${key}`);
    }
    assert.equal(typeof q.id, "string");
    assert.ok(q.id.length > 0, "题目 id 不应为空");
    assert.equal(typeof q.chapterId, "string");
    assert.ok(chapterIds.has(q.chapterId), `题目 ${q.id} 的 chapterId 应属于本项目章节`);
    assert.equal(typeof q.before, "string");
    assert.equal(typeof q.after, "string");
    assert.equal(typeof q.star, "boolean");
    assert.equal(typeof q.done, "boolean");
    assert.equal(typeof q.wrong, "boolean");
    assert.ok(!qids.has(q.id), "题目 ID 不应重复");
    qids.add(q.id);
  }
}

function assertSummary(row, detail) {
  assert.equal(row.id, detail.id);
  assert.equal(row.title, detail.title);
  assert.equal(row.total, detail.questions.length);
  assert.equal(
    row.done,
    detail.questions.filter((q) => Boolean(q.done)).length,
    "列表 done 应与题目状态一致",
  );
  assert.equal(
    row.wrong,
    detail.questions.filter((q) => Boolean(q.wrong)).length,
    "列表 wrong 应与题目状态一致",
  );
  assert.equal(row.star, detail.questions.filter(q => q.star).length);
}

async function expectError(res, status) {
  assert.equal(res.status, status);
  const body = await jsonOf(res);
  assert.ok(body && typeof body === "object" && !Array.isArray(body));
  assert.equal(typeof body.error, "string");
  assert.ok(body.error.length > 0, "失败响应应包含非空 error 字符串");
}

describe("API 黑盒契约（node:test + fetch）", () => {
  it("未登录访问受保护接口返回 401；注册后获得隔离会话", async () => {
    await expectError(await call("/api/projects", { cookie: "" }), 401);
    await expectError(await call("/api/auth/me", { cookie: "" }), 401);

    const reg = await call("/api/auth/register", {
      method: "POST",
      cookie: "",
      json: { username: "blackbox_a", password: "password123", displayName: "黑盒甲" },
    });
    assert.equal(reg.status, 201);
    sessionCookie = extractCookie(reg);
    assert.ok(sessionCookie.startsWith("zhijing_session="), "注册应下发会话 Cookie");
    const regBody = await jsonOf(reg);
    assert.equal(regBody.user.username, "blackbox_a");
  });

  it("暴露两个合成项目：ID/字段/类型完整，列表与详情一致", async () => {
    const rows = await getProjects();
    assert.ok(rows.length >= 2, "应至少有两个合成项目");

    for (const row of rows) {
      assert.ok(row && typeof row === "object" && !Array.isArray(row));
      for (const key of ["id", "title", "total", "done", "wrong", "star"]) {
        assert.ok(key in row, `项目缺少字段 ${key}`);
      }
      assert.equal(typeof row.id, "string");
      assert.ok(row.id.length > 0, "项目 id 不应为空");
      assert.equal(typeof row.title, "string");
      for (const key of ["total", "done", "wrong"]) {
        assert.equal(typeof row[key], "number", `项目 ${row.id} 的 ${key} 应为数字`);
        assert.ok(Number.isInteger(row[key]) && row[key] >= 0);
      }
      assert.ok(
        Number.isSafeInteger(row.star) && row.star >= 0,
        "项目 star 应为非负整数",
      );
    }

    const ids = rows.map((r) => r.id);
    assert.equal(new Set(ids).size, ids.length, "项目 ID 不应重复");
    projectA = rows[0];
    projectB = rows[1];
    assert.notEqual(projectA.id, projectB.id);

    const detailA = await getProject(projectA.id);
    const detailB = await getProject(projectB.id);
    assertDetailShape(detailA, projectA.id);
    assertDetailShape(detailB, projectB.id);
    assertSummary(findRow(rows, projectA.id), detailA);
    assertSummary(findRow(rows, projectB.id), detailB);
  });

  it("作答前不泄漏答案；空串=不会但返回正确答案；状态持久化且只影响目标题", async () => {
    const beforeA = await getProject(projectA.id);
    const beforeB = await getProject(projectB.id);

    for (const detail of [beforeA, beforeB]) {
      for (const q of detail.questions) {
        if (Boolean(q.done)) continue;
        for (const hidden of ["answer", "source", "location"]) {
          const value = q[hidden];
          assert.ok(
            value === undefined || value === null || value === "",
            `未作答题目 ${q.id} 不应泄漏 ${hidden}`,
          );
        }
      }
    }

    const candidates = beforeB.questions.filter(
      (q) => !q.done && !q.wrong && q.star === false,
    );
    assert.ok(candidates.length > 0, "项目 B 应至少有一道未作答、未收藏的题");
    qB = candidates[0];

    const res = await postAnswer(projectB.id, qB.id, "");
    assert.equal(res.status, 200);
    const body = await jsonOf(res);
    assert.equal(typeof body.correct, "boolean");
    assert.equal(body.correct, false, "空串=不会，不应判对");
    assert.equal(typeof body.answer, "string");
    assert.ok(body.answer.length > 0, "不会时也应返回正确答案");
    assert.equal(typeof body.source, "string");
    assert.equal(typeof body.location, "string");

    const afterB = await getProject(projectB.id);
    const afterQ = findQuestion(afterB, qB.id);
    assert.ok(afterQ.done, "作答后 done 应为 true");
    assert.equal(afterQ.star, false, "作答不应改变收藏状态");
    for (const q of beforeB.questions) {
      if (q.id === qB.id) continue;
      assert.deepEqual(findQuestion(afterB, q.id), q, "作答不应影响同项目其他题目");
    }
    assert.deepEqual(await getProject(projectA.id), beforeA, "项目间应隔离");

    const rows = await getProjects();
    assertSummary(findRow(rows, projectA.id), beforeA);
    assertSummary(findRow(rows, projectB.id), afterB);
  });

  it("错题记录：答错进入错题，原题重练答对后移出错题", async () => {
    const beforeA = await getProject(projectA.id);
    const candidates = beforeA.questions.filter(
      (q) => !q.done && !q.wrong && q.star === false,
    );
    assert.ok(candidates.length > 0, "项目 A 应至少有一道未作答、未收藏的题");
    qA = candidates[0];

    const beforeB = await getProject(projectB.id);
    const rowsBefore = await getProjects();
    const rowABefore = findRow(rowsBefore, projectA.id);
    const rowBBefore = findRow(rowsBefore, projectB.id);

    const resWrong = await postAnswer(projectA.id, qA.id, "__WRONG_ANSWER_9f3c2b__");
    assert.equal(resWrong.status, 200);
    const wrongBody = await jsonOf(resWrong);
    assert.equal(typeof wrongBody.correct, "boolean");
    assert.equal(wrongBody.correct, false);
    assert.equal(typeof wrongBody.answer, "string");
    assert.ok(wrongBody.answer.length > 0, "答错后应返回正确答案");
    assert.equal(typeof wrongBody.source, "string");
    assert.equal(typeof wrongBody.location, "string");

    const afterWrongA = await getProject(projectA.id);
    const wrongQ = findQuestion(afterWrongA, qA.id);
    assert.ok(wrongQ.done, "答错后 done 应为 true");
    assert.ok(wrongQ.wrong, "答错后应标记为错题");
    assert.equal(wrongQ.star, false);
    for (const q of beforeA.questions) {
      if (q.id === qA.id) continue;
      assert.deepEqual(findQuestion(afterWrongA, q.id), q, "答错只影响目标题");
    }
    assert.deepEqual(await getProject(projectB.id), beforeB, "答错不应影响其他项目");

    const rowsWrong = await getProjects();
    const rowAWrong = findRow(rowsWrong, projectA.id);
    assert.equal(rowAWrong.done, rowABefore.done + 1);
    assert.equal(rowAWrong.wrong, rowABefore.wrong + 1);
    assert.equal(rowAWrong.star, rowABefore.star);
    assertSummary(rowAWrong, afterWrongA);
    assert.deepEqual(findRow(rowsWrong, projectB.id), rowBBefore);

    // 用错题响应返回的正确答案重练同一道题
    const resRight = await postAnswer(projectA.id, qA.id, wrongBody.answer);
    assert.equal(resRight.status, 200);
    const rightBody = await jsonOf(resRight);
    assert.equal(typeof rightBody.correct, "boolean");
    assert.equal(rightBody.correct, true, "提交返回的正确答案应判对");
    assert.equal(typeof rightBody.answer, "string");
    assert.equal(typeof rightBody.source, "string");
    assert.equal(typeof rightBody.location, "string");

    const afterRightA = await getProject(projectA.id);
    const rightQ = findQuestion(afterRightA, qA.id);
    assert.ok(rightQ.done);
    assert.ok(!rightQ.wrong, "重练答对后应移出错题");
    for (const q of beforeA.questions) {
      if (q.id === qA.id) continue;
      assert.deepEqual(findQuestion(afterRightA, q.id), q);
    }
    assert.deepEqual(await getProject(projectB.id), beforeB);

    const rowsRight = await getProjects();
    const rowARight = findRow(rowsRight, projectA.id);
    assert.equal(rowARight.done, rowABefore.done + 1);
    assert.equal(rowARight.wrong, rowABefore.wrong);
    assert.equal(rowARight.star, rowABefore.star);
    assertSummary(rowARight, afterRightA);
    assert.deepEqual(findRow(rowsRight, projectB.id), rowBBefore);
  });

  it("收藏：切换、幂等、持久化、汇总一致且不影响其他题/项目", async () => {
    const beforeA = await getProject(projectA.id);
    const beforeB = await getProject(projectB.id);
    const rowsBefore = await getProjects();
    const rowABefore = findRow(rowsBefore, projectA.id);
    const rowBBefore = findRow(rowsBefore, projectB.id);
    assert.equal(findQuestion(beforeB, qB.id).star, false);

    const resOn = await putStar(projectB.id, qB.id, { star: true });
    assert.equal(resOn.status, 200);
    const onBody = await jsonOf(resOn);
    assert.equal(typeof onBody.star, "boolean");
    assert.equal(onBody.star, true);

    const afterOn = await getProject(projectB.id);
    assert.equal(findQuestion(afterOn, qB.id).star, true);
    for (const q of beforeB.questions) {
      if (q.id === qB.id) continue;
      assert.deepEqual(findQuestion(afterOn, q.id), q, "收藏不应影响同项目其他题目");
    }
    assert.deepEqual(await getProject(projectA.id), beforeA, "收藏不应影响其他项目");

    const rowsOn = await getProjects();
    const rowBOn = findRow(rowsOn, projectB.id);
    assertSummary(rowBOn, afterOn);
    assert.deepEqual(findRow(rowsOn, projectA.id), rowABefore);
    assertSummary(findRow(rowsOn, projectA.id), beforeA);

    // 重复收藏应幂等，不重复计数
    const resOnAgain = await putStar(projectB.id, qB.id, { star: true });
    assert.equal(resOnAgain.status, 200);
    assert.equal((await jsonOf(resOnAgain)).star, true);
    assert.deepEqual(await getProject(projectB.id), afterOn);
    assert.deepEqual(await getProjects(), rowsOn);

    const resOff = await putStar(projectB.id, qB.id, { star: false });
    assert.equal(resOff.status, 200);
    const offBody = await jsonOf(resOff);
    assert.equal(typeof offBody.star, "boolean");
    assert.equal(offBody.star, false);

    const afterOff = await getProject(projectB.id);
    assert.equal(findQuestion(afterOff, qB.id).star, false);
    assert.deepEqual(afterOff, beforeB, "取消收藏后应恢复原状态");
    const rowsOff = await getProjects();
    assert.deepEqual(findRow(rowsOff, projectB.id), rowBBefore);
    assert.deepEqual(findRow(rowsOff, projectA.id), rowABefore);
    assertSummary(findRow(rowsOff, projectB.id), afterOff);
  });

  it("未知项目/题目返回 404，类型错误返回 400 且不修改状态", async () => {
    const beforeA = await getProject(projectA.id);
    const beforeB = await getProject(projectB.id);
    const beforeRows = await getProjects();
    const missingProject = "__missing_project__";
    const missingQuestion = "__missing_question__";

    // 未知项目 / 未知题目
    await expectError(await call(projectPath(missingProject)), 404);
    await expectError(await postAnswer(missingProject, qA.id, "x"), 404);
    await expectError(await postAnswer(projectA.id, missingQuestion, "x"), 404);
    await expectError(await putStar(missingProject, qA.id, { star: true }), 404);
    await expectError(await putStar(projectA.id, missingQuestion, { star: true }), 404);

    // answer 类型错误 / 缺失 / 非法 JSON
    for (const bad of [
      { answer: 123 },
      { answer: true },
      { answer: null },
      { answer: ["x"] },
      { answer: { x: 1 } },
      {},
    ]) {
      await expectError(await postAnswerRaw(projectA.id, qA.id, JSON.stringify(bad)), 400);
    }
    await expectError(await postAnswer(projectA.id, qA.id, []), 400);
    await expectError(await postAnswerRaw(projectA.id, qA.id, "{not-json"), 400);

    // star 类型错误 / 缺失 / 非法 JSON
    for (const bad of [
      { star: "true" },
      { star: 1 },
      { star: 0 },
      { star: null },
      { star: [] },
      {},
    ]) {
      await expectError(await putStar(projectA.id, qA.id, bad), 400);
    }
    await expectError(await putStar(projectA.id, qA.id, [true]), 400);
    await expectError(await putStarRaw(projectA.id, qA.id, "{not-json"), 400);

    // 所有失败请求都不应留下副作用
    assert.deepEqual(await getProject(projectA.id), beforeA);
    assert.deepEqual(await getProject(projectB.id), beforeB);
    assert.deepEqual(await getProjects(), beforeRows);
  });

  it("多用户隔离：第二个账号看不到第一个账号的练习与收藏进度", async () => {
    const regB = await call("/api/auth/register", {
      method: "POST",
      cookie: "",
      json: { username: "blackbox_b", password: "password123", displayName: "黑盒乙" },
    });
    assert.equal(regB.status, 201);
    const cookieB = extractCookie(regB);
    assert.ok(cookieB && cookieB !== sessionCookie);

    const resProjectsB = await call("/api/projects", { cookie: cookieB });
    assert.equal(resProjectsB.status, 200);
    const rowsB = await jsonOf(resProjectsB);
    for (const row of rowsB) {
      assert.equal(row.done, 0);
      assert.equal(row.wrong, 0);
      assert.equal(row.star, 0);
    }
  });
});
