import test from "node:test";
import assert from "node:assert/strict";
import { mkdtemp, realpath, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
  ANALYZE_AUDIO,
  ANALYZE_VIDEO,
  FAST_DECISION,
  createMultimodalToolsExtension,
} from "../runtime/multimodal-tools.mjs";

async function setup(t, { multimodalTools = {}, globalCoordinator = false, fetchImpl, remoteWorkspace = false, remoteFs = null } = {}) {
  const cwd = await realpath(await mkdtemp(join(tmpdir(), "umeko-mm-tools-")));
  t.after(() => rm(cwd, { recursive: true, force: true }));
  const tools = [];
  const requests = [];
  const config = {
    gateway: "http://127.0.0.1:45678/",
    token: "fixture-secret-token-xyz",
    globalCoordinator,
    remoteWorkspace,
    multimodalTools,
  };
  const pi = {
    registerTool: tool => tools.push(tool),
  };
  createMultimodalToolsExtension({
    getConfig: () => config,
    getGenerationContextId: () => "task-fixture",
    getRemoteFs: () => remoteFs,
    fetchImpl: async (url, options) => {
      requests.push({
        url: String(url),
        headers: options.headers,
        body: JSON.parse(options.body),
      });
      if (fetchImpl) return fetchImpl(url, options);
      return new Response(JSON.stringify({ text: "ok", model: "m1", provider: "p1" }), { status: 200 });
    },
  })(pi);
  const ctx = { cwd };
  const run = (name, params, signal = new AbortController().signal) => {
    const tool = tools.find(item => item.name === name);
    assert.ok(tool, `expected tool ${name} to be registered`);
    return tool.execute("call-1", params, signal, () => {}, ctx);
  };
  return { cwd, tools, requests, config, run };
}

test("only enabled multimodal tools register, and globalCoordinator disables all", async t => {
  const none = await setup(t, {});
  assert.deepEqual(none.tools, []);

  const videoOnly = await setup(t, { multimodalTools: { video: { enabled: true } } });
  assert.deepEqual(videoOnly.tools.map(item => item.name), [ANALYZE_VIDEO]);

  const all = await setup(t, {
    multimodalTools: {
      video: { enabled: true },
      audioUnderstanding: { enabled: true },
      decision: { enabled: true },
    },
  });
  assert.deepEqual(all.tools.map(item => item.name), [ANALYZE_VIDEO, ANALYZE_AUDIO, FAST_DECISION]);

  const coord = await setup(t, {
    globalCoordinator: true,
    multimodalTools: {
      video: { enabled: true },
      audioUnderstanding: { enabled: true },
      decision: { enabled: true },
    },
  });
  assert.deepEqual(coord.tools, []);
});

test("analyze_video reads file, posts base64 with question, and validates inputs", async t => {
  const f = await setup(t, {
    multimodalTools: { video: { enabled: true } },
    fetchImpl: async () => new Response(JSON.stringify({
      text: "A cat jumps onto a desk.",
      model: "gemini-2.5-flash",
      provider: "Google Gemini",
    }), { status: 200 }),
  });

  await writeFile(join(f.cwd, "clip.mp4"), Buffer.from("video-bytes"));
  const result = await f.run(ANALYZE_VIDEO, { path: "clip.mp4", question: "Describe action" });
  assert.equal(result.content[0].text, "A cat jumps onto a desk.");
  assert.deepEqual(result.details, { model: "gemini-2.5-flash", provider: "Google Gemini" });
  assert.ok(!JSON.stringify(result).includes("fixture-secret-token-xyz"));

  assert.equal(f.requests.length, 1);
  assert.equal(f.requests[0].body.generationContextId, "task-fixture");
  assert.equal(f.requests[0].url, "http://127.0.0.1:45678/umeko/analyze-video");
  assert.equal(f.requests[0].headers.Authorization, "Bearer fixture-secret-token-xyz");
  assert.equal(f.requests[0].body.filename, "clip.mp4");
  assert.equal(Buffer.from(f.requests[0].body.data, "base64").toString(), "video-bytes");
  assert.equal(f.requests[0].body.question, "Describe action");

  await writeFile(join(f.cwd, "notes.txt"), "not video");
  await assert.rejects(() => f.run(ANALYZE_VIDEO, { path: "notes.txt" }), /unsupported/i);

  await writeFile(join(f.cwd, "empty.mp4"), Buffer.alloc(0));
  await assert.rejects(() => f.run(ANALYZE_VIDEO, { path: "empty.mp4" }), /empty|missing/i);

  // Disabled dynamically before execution
  f.config.multimodalTools.video.enabled = false;
  await assert.rejects(() => f.run(ANALYZE_VIDEO, { path: "clip.mp4" }), /not enabled/i);
});

test("analyze_audio reads audio file and propagates gateway errors", async t => {
  let fail = false;
  const f = await setup(t, {
    multimodalTools: { audioUnderstanding: { enabled: true } },
    fetchImpl: async () => fail
      ? new Response(JSON.stringify({ error: { message: "Quota exceeded" } }), { status: 429 })
      : new Response(JSON.stringify({
        text: "Speaker A approves the proposal.",
        model: "gpt-6.3-astra",
        provider: "OpenAI Compat",
      }), { status: 200 }),
  });

  await writeFile(join(f.cwd, "call.m4a"), Buffer.from("audio-bytes"));
  const result = await f.run(ANALYZE_AUDIO, { path: "call.m4a" });
  assert.equal(result.content[0].text, "Speaker A approves the proposal.");
  assert.deepEqual(result.details, { model: "gpt-6.3-astra", provider: "OpenAI Compat" });
  assert.equal(f.requests[0].body.generationContextId, "task-fixture");
  assert.equal(f.requests[0].url, "http://127.0.0.1:45678/umeko/analyze-audio");
  assert.equal(f.requests[0].body.filename, "call.m4a");
  assert.equal(f.requests[0].body.question, undefined);

  fail = true;
  await assert.rejects(() => f.run(ANALYZE_AUDIO, { path: "call.m4a" }), /Quota exceeded/);
});

test("fast_decision posts text, questions, and optional attachments", async t => {
  const f = await setup(t, {
    multimodalTools: { decision: { enabled: true } },
    fetchImpl: async () => new Response(JSON.stringify({
      model: "gemini-decision-2",
      provider: "Google Gemini",
      latencyMs: 42,
      decisions: {
        urgent: { value: true, confidence: 0.95 },
        queue: { choice: "billing", confidence: 0.9 },
      },
    }), { status: 200 }),
  });

  await writeFile(join(f.cwd, "shot.png"), Buffer.from("png-data"));
  await writeFile(join(f.cwd, "doc.pdf"), Buffer.from("pdf-data"));
  const questions = {
    urgent: { type: "noul", instructions: "Is it urgent?" },
    queue: { type: "choice", instructions: "Select team", options: ["billing", "support"] },
  };
  const result = await f.run(FAST_DECISION, {
    input: "Invoice payment failed twice.",
    questions,
    paths: ["shot.png", "doc.pdf"],
  });
  assert.match(result.content[0].text, /gemini-decision-2/);
  assert.match(result.content[0].text, /42ms/);
  assert.match(result.content[0].text, /queue: billing/);
  assert.deepEqual(result.details, {
    model: "gemini-decision-2",
    provider: "Google Gemini",
    latencyMs: 42,
    decisions: {
      urgent: { value: true, confidence: 0.95 },
      queue: { choice: "billing", confidence: 0.9 },
    },
  });
  assert.equal(f.requests[0].body.generationContextId, "task-fixture");
  assert.equal(f.requests[0].url, "http://127.0.0.1:45678/umeko/fast-decision");
  assert.equal(f.requests[0].body.files.length, 2);
  assert.equal(f.requests[0].body.files[0].filename, "shot.png");
  assert.equal(f.requests[0].body.files[1].filename, "doc.pdf");

  await assert.rejects(
    () => f.run(FAST_DECISION, { input: "x", questions: {} }),
    /1 and 1000/,
  );
  await assert.rejects(
    () => f.run(FAST_DECISION, { input: "x", questions, paths: ["a.png", "b.png", "c.png", "d.png", "e.png"] }),
    /At most 4/,
  );
});

test("remote workspace files are resolved and read via remoteFs", async t => {
  const localCache = await realpath(await mkdtemp(join(tmpdir(), "umeko-mm-remote-")));
  t.after(() => rm(localCache, { recursive: true, force: true }));
  const cachedFile = join(localCache, "demo.mp4");
  await writeFile(cachedFile, Buffer.from("remote-video"));

  const remoteFs = {
    context: async () => ({ remoteRoot: "/srv/proj", platform: "linux" }),
    resolveKnown: p => `/srv/proj/${p}`,
    stat: async p => (p === "/srv/proj/demo.mp4" ? { isFile: true, size: 12 } : null),
    download: async () => cachedFile,
  };
  const f = await setup(t, {
    remoteWorkspace: true,
    remoteFs,
    multimodalTools: { video: { enabled: true } },
  });
  const result = await f.run(ANALYZE_VIDEO, { path: "demo.mp4" });
  assert.equal(result.content[0].text, "ok");
  assert.equal(Buffer.from(f.requests[0].body.data, "base64").toString(), "remote-video");
});
