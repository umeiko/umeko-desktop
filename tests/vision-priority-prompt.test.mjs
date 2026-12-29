import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs';
import { rm } from 'node:fs/promises';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import {
  ANALYZE_IMAGE,
  VISION_ROUTING_PROMPT,
  VISION_ROUTING_SOURCE_ID,
  VISION_ROUTING_SOURCE_NAME,
  buildNonVisionGuidance,
  createAuxiliaryVision,
  selectVisionModelHints,
  visionRoutingAllowed,
} from '../runtime/auxiliary-vision.mjs';
import { createSystemPromptController } from '../runtime/system-prompt.mjs';

const root = fileURLToPath(new URL('../', import.meta.url));
const bridgePath = join(root, 'runtime/releases/coding-1.5.2/bridge.mjs');
const flattenTree = (nodes = []) => nodes.flatMap(node => [node, ...flattenTree(node.children || [])]);
const systemMessagesOf = body => (body?.messages || []).filter(message => message.role === 'system');
const combinedSystemText = body => systemMessagesOf(body).map(message =>
  typeof message.content === 'string' ? message.content : JSON.stringify(message.content),
).join('\n\n');

async function withBridge(t, check) {
  const dir = mkdtempSync(join(tmpdir(), 'umeko-vision-priority-'));
  const workspace = join(dir, 'workspace');
  const agentDir = join(dir, 'agent');
  mkdirSync(workspace, { recursive: true });
  mkdirSync(agentDir, { recursive: true });
  writeFileSync(join(agentDir, 'settings.json'), JSON.stringify({ retry: { enabled: false }, cacheWarming: 'off' }));
  const requests = [];
  const server = createServer(async (req, res) => {
    let raw = '';
    for await (const chunk of req) raw += chunk;
    const body = JSON.parse(raw);
    requests.push(body);
    const common = { id: 'vision-priority-test', object: 'chat.completion.chunk', created: 1, model: body.model };
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    res.end(
      `data: ${JSON.stringify({ ...common, choices: [{ index: 0, delta: { role: 'assistant', content: 'ok' }, finish_reason: null }] })}\n\n` +
      `data: ${JSON.stringify({ ...common, choices: [{ index: 0, delta: {}, finish_reason: 'stop' }] })}\n\n` +
      'data: [DONE]\n\n',
    );
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');

  const child = spawn(process.execPath, [bridgePath], {
    cwd: workspace,
    stdio: ['pipe', 'pipe', 'pipe'],
    windowsHide: true,
  });
  let stderr = '';
  child.stderr.on('data', chunk => { stderr += chunk; });
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();

  t.after(async () => {
    if (child.exitCode === null) {
      child.stdin.write(JSON.stringify({ type: 'shutdown' }) + '\n');
      await once(child, 'exit');
    }
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
    await rm(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 });
  });

  async function command(payload) {
    child.stdin.write(JSON.stringify(payload) + '\n');
    const events = [];
    for (;;) {
      const next = await lines.next();
      assert.ok(!next.done, stderr);
      const event = JSON.parse(next.value);
      events.push(event);
      if (event.type === 'done') break;
    }
    assert.deepEqual(events.filter(event => event.type === 'error'), [], stderr);
    return events;
  }

  const baseInput = {
    gateway: `http://127.0.0.1:${server.address().port}/`,
    token: 'fixture',
    workspace,
    defaultCwd: workspace,
    agentDir,
    sessionDir: join(dir, 'sessions'),
    systemPromptStateDir: join(dir, 'system-prompts'),
    agent: { safeMode: true, autoCompaction: false },
  };
  await check({ baseInput, command, requests });
}

test('selectVisionModelHints prioritizes Qwen vision models, excludes non-vision/active, and caps count', () => {
  const models = [
    { id: 'deepseek-chat', input: ['text'] },
    { id: 'gpt-4o', input: ['text', 'image'] },
    { id: 'claude-sonnet', input: ['text', 'image'] },
    { id: 'qwen3-vl-plus', input: ['text', 'image'] },
    { id: 'Qwen2.5-VL-72B', input: ['text', 'image'] },
    { id: 'alias-vl', modelName: 'qwen-vl-max', input: ['text', 'image'] },
    { id: 'gemini-2.5-pro', input: ['text', 'image'] },
    { id: 'vision-1', input: ['text', 'image'] },
    { id: 'vision-2', input: ['text', 'image'] },
    { id: 'vision-3', input: ['text', 'image'] },
    { id: 'vision-4', input: ['text', 'image'] },
    { id: 'vision-5', input: ['text', 'image'] },
    { id: 'gpt-4o', input: ['text', 'image'] },
    { id: '@umeko/model group', input: ['text', 'image'] },
    { id: 'malformed-string-input', input: 'image' },
    { id: 'malformed-null-input', input: null },
  ];

  const hints = selectVisionModelHints(models, {
    providerId: 'dashscope',
    model: 'qwen3-vl-plus',
    modelName: 'qwen3-vl-plus-latest',
    toolEnabled: true,
  }, { activeModelId: 'deepseek-chat' });

  assert.equal(hints.auxiliaryEnabled, true);
  assert.equal(hints.auxiliaryLabel, 'qwen3-vl-plus-latest');
  assert.equal(hints.totalVisionModels, 11);
  assert.equal(hints.truncated, true);
  assert.equal(hints.visionModels.length, 8);
  assert.deepEqual(hints.visionModels.slice(0, 3), [
    'umeko/alias-vl',
    'umeko/Qwen2.5-VL-72B',
    'umeko/qwen3-vl-plus',
  ]);
  assert.deepEqual(hints.visionModels.slice(3), [
    'umeko/claude-sonnet',
    'umeko/gemini-2.5-pro',
    'umeko/gpt-4o',
    'umeko/vision-1',
    'umeko/vision-2',
  ]);

  const excludingActive = selectVisionModelHints(models, {}, { activeModelId: 'qwen3-vl-plus', limit: 4 });
  assert.equal(excludingActive.visionModels.includes('umeko/qwen3-vl-plus'), false);
  assert.equal(excludingActive.visionModels.length, 4);

  const disabledAux = selectVisionModelHints(models, { model: 'qwen3-vl-plus', toolEnabled: false });
  assert.equal(disabledAux.auxiliaryEnabled, false);

  const blankAux = selectVisionModelHints(models, { model: '   \n\t ', modelName: '  ', toolEnabled: true });
  assert.equal(blankAux.auxiliaryEnabled, false);
  assert.equal(blankAux.auxiliaryModel, '');
  assert.equal(blankAux.auxiliaryLabel, '');

  const blankLabelAux = selectVisionModelHints(models, { model: ' qwen3-vl-plus ', modelName: '   ', toolEnabled: true });
  assert.equal(blankLabelAux.auxiliaryEnabled, true);
  assert.equal(blankLabelAux.auxiliaryModel, 'qwen3-vl-plus');
  assert.equal(blankLabelAux.auxiliaryLabel, 'qwen3-vl-plus');
});

test('buildNonVisionGuidance adapts to tool availability, suppresses tool-less subagents, and skips OCR fallback', () => {
  const models = [
    { id: 'deepseek-chat', input: ['text'] },
    { id: 'gpt-4o', input: ['text', 'image'] },
    { id: 'qwen3-vl-plus', input: ['text', 'image'] },
  ];
  const withAuxAndSubagent = buildNonVisionGuidance({
    model: { id: 'deepseek-chat', input: ['text'] },
    models,
    auxiliaryVision: { model: 'qwen3-vl-plus', modelName: 'qwen3-vl-plus', toolEnabled: true },
    activeTools: ['read', ANALYZE_IMAGE, 'subagent', 'umeko_desktop'],
  });
  assert.match(withAuxAndSubagent, /Active model "deepseek-chat" does not support native image\/vision input/);
  assert.match(withAuxAndSubagent, /analyze_image \(configured vision model: qwen3-vl-plus\)/);
  assert.ok(withAuxAndSubagent.indexOf('umeko/qwen3-vl-plus') < withAuxAndSubagent.indexOf('umeko/gpt-4o'));
  assert.match(withAuxAndSubagent, /instead of OCR tools or OCR scripts/);

  const subagentOnlyAux = buildNonVisionGuidance({
    model: { id: 'deepseek-chat', input: ['text'] },
    models,
    auxiliaryVision: { model: 'qwen3-vl-plus', modelName: 'qwen3-vl-plus', toolEnabled: true },
    activeTools: ['read', ANALYZE_IMAGE],
  });
  assert.match(subagentOnlyAux, /analyze_image/);
  assert.doesNotMatch(subagentOnlyAux, /via subagent/);

  const toollessSubagent = buildNonVisionGuidance({
    model: { id: 'deepseek-chat', input: ['text'] },
    models,
    auxiliaryVision: { model: 'qwen3-vl-plus', modelName: 'qwen3-vl-plus', toolEnabled: true },
    activeTools: ['read', 'grep', 'find', 'ls'],
  });
  assert.equal(toollessSubagent, '');

  const unconfiguredAuxOnly = buildNonVisionGuidance({
    model: { id: 'deepseek-chat', input: ['text'] },
    models,
    auxiliaryVision: {},
    activeTools: ['read', ANALYZE_IMAGE],
  });
  assert.equal(unconfiguredAuxOnly, '');

  const host = createAuxiliaryVision({
    getConfig: () => ({ models, auxiliaryVision: { model: 'qwen3-vl-plus', toolEnabled: true } }),
  });
  let handler;
  host.promptExtension({
    on: (name, callback) => { if (name === 'before_agent_start') handler = callback; },
    getActiveTools: () => ['read', 'grep', 'find', 'ls'],
  });
  const promptEvent = { systemPromptOptions: { sections: {} }, systemPrompt: 'Base prompt' };
  const result = handler(promptEvent, { model: { id: 'deepseek-chat', input: ['text'] } });
  assert.equal(result, undefined);
  assert.equal(promptEvent.systemPromptOptions.sections.vision_routing, undefined);

  const noVisionConfigured = buildNonVisionGuidance({
    model: { id: 'deepseek-chat', input: ['text'] },
    models: [{ id: 'deepseek-chat', input: ['text'] }],
    auxiliaryVision: {},
    activeTools: ['read', 'subagent', 'umeko_desktop'],
  });
  assert.match(noVisionConfigured, /umeko_desktop models\.list/);
  assert.match(noVisionConfigured, /Qwen vision models/);

  const ocrSession = buildNonVisionGuidance({
    model: { id: 'deepseek-chat', input: ['text'] },
    models,
    auxiliaryVision: { ocrFallback: { allowed: true, targets: [] } },
  });
  assert.equal(ocrSession, '');
});

test('visionRoutingAllowed excludes Quick OCR, restricted Cowork without vision tools, coordinator, IM, and isolated plugins', () => {
  assert.equal(visionRoutingAllowed({ models: [{ id: 'text' }] }), true);
  assert.equal(visionRoutingAllowed({ cowork: { fullTools: true, allowedTools: ['read'] } }), true);
  assert.equal(visionRoutingAllowed({ cowork: { allowedTools: ['read', ANALYZE_IMAGE] } }), true);
  assert.equal(visionRoutingAllowed({ cowork: { allowedTools: ['read'] } }), false);
  assert.equal(visionRoutingAllowed({ cowork: { allowedTools: ['read', 'grep'], subagents: [] } }), false);
  assert.equal(visionRoutingAllowed({ auxiliaryVision: { ocrFallback: { allowed: true, targets: [] } } }), false);
  assert.equal(visionRoutingAllowed({ globalCoordinator: true }), false);
  assert.equal(visionRoutingAllowed({ imChannel: true }), false);
  assert.equal(visionRoutingAllowed({ pluginSessionPolicy: { isolatedContext: true, allowedTools: [] } }), false);
  assert.equal(visionRoutingAllowed({ pluginSessionPolicy: { allowedTools: ['read'] } }), false);
  assert.equal(visionRoutingAllowed({ pluginSessionPolicy: { allowedTools: ['read', ANALYZE_IMAGE] } }), true);
});

test('SystemPromptController.isAppendSourceEnabled respects toggle(false)->toggle(true)->blank edit and group toggles', async t => {
  const dir = mkdtempSync(join(tmpdir(), 'umeko-vision-spc-'));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const controller = await createSystemPromptController({
    cwd: dir,
    agentDir: dir,
    stateDir: join(dir, 'state'),
    enabled: false,
    appendSources: [{ id: VISION_ROUTING_SOURCE_ID, name: VISION_ROUTING_SOURCE_NAME, text: VISION_ROUTING_PROMPT }],
  });
  controller.session = { _baseSystemPromptOptions: { cwd: dir, appendSystemPrompt: VISION_ROUTING_PROMPT } };
  controller.loader = { getAppendSystemPrompt: () => [VISION_ROUTING_PROMPT], getAppendSystemPromptSources: () => [] };
  const initial = controller.refresh();
  const groupNode = initial.tree.find(node => node.labelKey === 'group:umeko');
  const leafNode = flattenTree(initial.tree).find(node => node.labelKey === `umeko:${VISION_ROUTING_SOURCE_ID}`);
  assert.ok(groupNode && leafNode);

  assert.equal(controller.isAppendSourceEnabled(VISION_ROUTING_SOURCE_ID), true);
  await controller.mutate({ action: 'toggle', id: leafNode.id, enabled: false });
  assert.equal(controller.isAppendSourceEnabled(VISION_ROUTING_SOURCE_ID), true, 'Disabled controller preserves default behavior');

  controller.setEnabled(true);
  assert.equal(controller.isAppendSourceEnabled(VISION_ROUTING_SOURCE_ID), false);
  await controller.mutate({ action: 'toggle', id: leafNode.id, enabled: true });
  assert.equal(controller.isAppendSourceEnabled(VISION_ROUTING_SOURCE_ID), true);
  await controller.mutate({ action: 'save', id: leafNode.id, text: '   \n' });
  assert.equal(
    controller.isAppendSourceEnabled(VISION_ROUTING_SOURCE_ID),
    false,
    'Explicit toggle(true) must not short-circuit blank-edit suppression',
  );
  await controller.mutate({ action: 'save', id: leafNode.id, text: 'Use Qwen-VL first.' });
  assert.equal(controller.isAppendSourceEnabled(VISION_ROUTING_SOURCE_ID), true);
  await controller.mutate({ action: 'toggle', id: groupNode.id, enabled: false });
  assert.equal(controller.isAppendSourceEnabled(VISION_ROUTING_SOURCE_ID), false, 'Disabling parent Umeko group disables vision-routing');
  await controller.mutate({ action: 'toggle', id: groupNode.id, enabled: true });
  assert.equal(controller.isAppendSourceEnabled(VISION_ROUTING_SOURCE_ID), true);
  await controller.mutate({ action: 'save', id: leafNode.id, text: '\t  ' });
  assert.equal(controller.isAppendSourceEnabled(VISION_ROUTING_SOURCE_ID), false, 'Parent group toggle(true) must not bypass blank-edit suppression');
  await controller.mutate({ action: 'restore', id: leafNode.id });
  assert.equal(controller.isAppendSourceEnabled(VISION_ROUTING_SOURCE_ID), true);
});

test('real bridge exposes static section in SystemPromptController, injects Qwen-first non-vision hints, and keeps cache stable', { timeout: 60000 }, async t => {
  await withBridge(t, async ({ baseInput, command, requests }) => {
    const models = [
      { id: 'deepseek-chat', input: ['text'], contextWindow: 128000 },
      { id: 'gpt-4o', input: ['text', 'image'], contextWindow: 128000 },
      { id: 'claude-sonnet', input: ['text', 'image'], contextWindow: 128000 },
      { id: 'qwen3-vl-plus', input: ['text', 'image'], contextWindow: 128000 },
      { id: 'qwen2.5-vl-72b', input: ['text', 'image'], contextWindow: 128000 },
      ...Array.from({ length: 7 }, (_, i) => ({ id: `vision-extra-${i + 1}`, input: ['text', 'image'], contextWindow: 128000 })),
    ];

    const inspected = await command({
      ...baseInput,
      type: 'system-prompt',
      requestId: 'inspect-1',
      promptOperation: 'inspect',
      systemPromptEnabled: true,
      models,
      model: 'deepseek-chat',
      auxiliaryVision: {
        providerId: 'dashscope',
        model: 'qwen3-vl-plus',
        modelName: 'qwen3-vl-plus',
        providerName: 'DashScope',
        autoAnalyze: true,
        toolEnabled: true,
      },
    });
    const inspectEvent = inspected.find(event => event.type === 'system_prompt');
    assert.ok(inspectEvent?.result?.ok);
    const visionLeaf = flattenTree(inspectEvent.result.tree).find(node => node.labelKey === `umeko:${VISION_ROUTING_SOURCE_ID}`);
    assert.ok(visionLeaf, 'vision-routing source must be exposed under Umeko Desktop');
    assert.equal(visionLeaf.name, VISION_ROUTING_SOURCE_NAME);
    assert.equal(visionLeaf.originalText, VISION_ROUTING_PROMPT);
    assert.equal(visionLeaf.enabled, true);

    await command({ type: 'prompt', text: 'First turn on non-vision model', systemPromptEnabled: true });
    const postRunInspect = await command({ type: 'system-prompt', requestId: 'inspect-post-run', promptOperation: 'inspect', systemPromptEnabled: true });
    const dynamicVisionLeaf = flattenTree(postRunInspect.find(event => event.type === 'system_prompt').result.tree)
      .find(node => node.contributionKind === 'extension-section' && node.labelKey === 'section:vision_routing');
    assert.ok(dynamicVisionLeaf, 'Dynamic vision_routing section must carry labelKey section:vision_routing for UI i18n');
    const firstSystem = combinedSystemText(requests[0]);
    assert.ok(firstSystem.includes(VISION_ROUTING_PROMPT), 'Static vision-routing prompt must be present');
    assert.match(firstSystem, /<vision_routing>[\s\S]*Active model "deepseek-chat" does not support native image\/vision input/);
    assert.match(firstSystem, /analyze_image \(configured vision model: qwen3-vl-plus\)/);
    assert.match(firstSystem, /showing 8 of 11/);
    assert.ok(
      firstSystem.indexOf('umeko/qwen2.5-vl-72b') < firstSystem.indexOf('umeko/qwen3-vl-plus')
      && firstSystem.indexOf('umeko/qwen3-vl-plus') < firstSystem.indexOf('umeko/claude-sonnet')
      && firstSystem.indexOf('umeko/claude-sonnet') < firstSystem.indexOf('umeko/gpt-4o'),
      'Qwen vision models must appear before non-Qwen vision models in deterministic order',
    );
    assert.equal(firstSystem.includes('umeko/vision-extra-7'), false, 'Vision model hint list must be capped');

    await command({ type: 'prompt', text: 'Second turn on same non-vision model', systemPromptEnabled: true });
    assert.equal(
      systemMessagesOf(requests[1]).length,
      systemMessagesOf(requests[0]).length,
      'Repeated turn on the same non-vision model must not emit a new mid-conversation system update',
    );
    assert.equal(systemMessagesOf(requests[1])[0].content, systemMessagesOf(requests[0])[0].content);

    // Edit and restore the static section through SystemPromptController.
    const editedText = 'Custom workspace vision routing policy.';
    await command({ type: 'system-prompt', requestId: 'save-1', promptOperation: 'save', id: visionLeaf.id, text: editedText, systemPromptEnabled: true });
    await command({ type: 'prompt', text: 'Turn after editing static section', systemPromptEnabled: true });
    const editedSystem = combinedSystemText(requests[2]);
    assert.ok(editedSystem.includes(editedText));
    assert.equal(editedSystem.includes(VISION_ROUTING_PROMPT), false);

    await command({ type: 'system-prompt', requestId: 'restore-1', promptOperation: 'restore', id: visionLeaf.id, systemPromptEnabled: true });
    await command({ type: 'prompt', text: 'Turn after restoring static section', systemPromptEnabled: true });
    const restoredSystem = combinedSystemText(requests[3]);
    assert.ok(restoredSystem.includes(VISION_ROUTING_PROMPT));
    assert.equal(restoredSystem.includes(editedText), false);
  });
});

test('real bridge drops non-vision notice for native vision and updates cleanly on mid-session model switches', { timeout: 60000 }, async t => {
  await withBridge(t, async ({ baseInput, command, requests }) => {
    const models = [
      { id: 'deepseek-chat', input: ['text'], contextWindow: 128000 },
      { id: 'qwen3-vl-plus', input: ['text', 'image'], contextWindow: 128000 },
      { id: 'gpt-4o', input: ['text', 'image'], contextWindow: 128000 },
    ];

    // Turn 1: native vision active model -> static conditional guidance only, zero dynamic <vision_routing>.
    await command({
      ...baseInput,
      type: 'prompt',
      text: 'Turn 1 on native vision model',
      models,
      model: 'qwen3-vl-plus',
      auxiliaryVision: {},
    });
    const turn1System = combinedSystemText(requests[0]);
    assert.ok(turn1System.includes(VISION_ROUTING_PROMPT));
    assert.equal(turn1System.includes('<vision_routing>'), false, 'Native vision model must not receive non-vision runtime notice');

    // Turn 2: switch mid-session from native vision -> non-vision model.
    await command({ type: 'prompt', text: 'Turn 2 switched to non-vision', model: 'deepseek-chat' });
    const turn2System = combinedSystemText(requests[1]);
    assert.ok(turn2System.includes(VISION_ROUTING_PROMPT));
    assert.match(turn2System, /<vision_routing>[\s\S]*Active model "deepseek-chat" does not support native image\/vision input/);
    assert.ok(turn2System.indexOf('umeko/qwen3-vl-plus') < turn2System.indexOf('umeko/gpt-4o'));

    // Turn 3: switch mid-session from non-vision -> native vision model.
    await command({ type: 'prompt', text: 'Turn 3 switched back to native vision', model: 'qwen3-vl-plus' });
    const turn3System = combinedSystemText(requests[2]);
    assert.ok(turn3System.includes(VISION_ROUTING_PROMPT));
    assert.equal(turn3System.includes('<vision_routing>'), false, 'Switching back to native vision must drop <vision_routing>');
    assert.equal(turn3System.includes('Active model "deepseek-chat" does not support native image/vision input'), false);
    assert.equal(systemMessagesOf(requests[2])[0].content, systemMessagesOf(requests[0])[0].content);

    // Turn 4: switch mid-session back to non-vision model.
    await command({ type: 'prompt', text: 'Turn 4 switched back to non-vision', model: 'deepseek-chat' });
    const turn4System = combinedSystemText(requests[3]);
    assert.match(turn4System, /<vision_routing>[\s\S]*Active model "deepseek-chat" does not support native image\/vision input/);
    assert.equal(systemMessagesOf(requests[3])[0].content, systemMessagesOf(requests[1])[0].content);
  });
});

test('disabling vision-routing in SystemPromptController suppresses both static and dynamic vision guidance', { timeout: 60000 }, async t => {
  await withBridge(t, async ({ baseInput, command, requests }) => {
    const models = [
      { id: 'deepseek-chat', input: ['text'], contextWindow: 128000 },
      { id: 'qwen3-vl-plus', input: ['text', 'image'], contextWindow: 128000 },
    ];
    const inspected = await command({
      ...baseInput,
      type: 'system-prompt',
      requestId: 'inspect-toggle',
      promptOperation: 'inspect',
      systemPromptEnabled: true,
      models,
      model: 'deepseek-chat',
      auxiliaryVision: { providerId: 'p', model: 'qwen3-vl-plus', modelName: 'qwen3-vl-plus', toolEnabled: true },
    });
    const inspectedTree = inspected.find(event => event.type === 'system_prompt').result.tree;
    const umekoGroup = inspectedTree.find(node => node.labelKey === 'group:umeko');
    const visionLeaf = flattenTree(inspectedTree)
      .find(node => node.labelKey === `umeko:${VISION_ROUTING_SOURCE_ID}`);
    assert.ok(umekoGroup && visionLeaf);

    await command({
      type: 'system-prompt',
      requestId: 'disable-vision',
      promptOperation: 'toggle',
      id: visionLeaf.id,
      enabled: false,
      systemPromptEnabled: true,
    });
    await command({ type: 'prompt', text: 'Prompt while vision-routing is disabled', systemPromptEnabled: true });
    const disabledSystem = combinedSystemText(requests[0]);
    assert.equal(disabledSystem.includes(VISION_ROUTING_PROMPT), false);
    assert.equal(disabledSystem.includes('<vision_routing>'), false);
    assert.equal(disabledSystem.includes('does not support native image/vision input'), false);

    await command({
      type: 'system-prompt',
      requestId: 'enable-vision',
      promptOperation: 'toggle',
      id: visionLeaf.id,
      enabled: true,
      systemPromptEnabled: true,
    });
    await command({ type: 'prompt', text: 'Prompt after re-enabling vision-routing', systemPromptEnabled: true });
    const enabledSystem = combinedSystemText(requests[1]);
    assert.ok(enabledSystem.includes(VISION_ROUTING_PROMPT));
    assert.match(enabledSystem, /<vision_routing>[\s\S]*Active model "deepseek-chat" does not support native image\/vision input/);

    // Explicit toggle(true) followed by blank edit must still suppress both static and dynamic sections.
    await command({
      type: 'system-prompt',
      requestId: 'blank-vision',
      promptOperation: 'save',
      id: visionLeaf.id,
      text: '   \n',
      systemPromptEnabled: true,
    });
    await command({ type: 'prompt', text: 'Prompt after blanking vision-routing', systemPromptEnabled: true });
    const blankedSystem = combinedSystemText(requests[2]);
    assert.equal(blankedSystem.includes(VISION_ROUTING_PROMPT), false);
    assert.equal(blankedSystem.includes('<vision_routing>'), false);

    // Restore, then disable the parent Umeko Desktop group.
    await command({
      type: 'system-prompt',
      requestId: 'restore-vision',
      promptOperation: 'restore',
      id: visionLeaf.id,
      systemPromptEnabled: true,
    });
    await command({
      type: 'system-prompt',
      requestId: 'disable-umeko-group',
      promptOperation: 'toggle',
      id: umekoGroup.id,
      enabled: false,
      systemPromptEnabled: true,
    });
    await command({ type: 'prompt', text: 'Prompt while Umeko Desktop group is disabled', systemPromptEnabled: true });
    const groupDisabledSystem = combinedSystemText(requests[3]);
    assert.equal(groupDisabledSystem.includes(VISION_ROUTING_PROMPT), false);
    assert.equal(groupDisabledSystem.includes('<vision_routing>'), false);
  });
});

test('restricted Cowork without vision tools, globalCoordinator, and imChannel do not receive vision-routing prompts', { timeout: 60000 }, async t => {
  const models = [
    { id: 'deepseek-chat', input: ['text'], contextWindow: 128000 },
    { id: 'qwen3-vl-plus', input: ['text', 'image'], contextWindow: 128000 },
  ];
  const scenarios = [
    { name: 'restricted Cowork without vision tools', extra: { cowork: { allowedTools: ['read'], skillPaths: [], subagents: [] } } },
    { name: 'globalCoordinator', extra: { globalCoordinator: true } },
    { name: 'imChannel', extra: { imChannel: true } },
  ];
  for (const scenario of scenarios) {
    await t.test(scenario.name, async sub => {
      await withBridge(sub, async ({ baseInput, command, requests }) => {
        const inspected = await command({
          ...baseInput,
          ...scenario.extra,
          type: 'system-prompt',
          requestId: 'excluded-inspect',
          promptOperation: 'inspect',
          models,
          model: 'deepseek-chat',
          auxiliaryVision: { providerId: 'p', model: 'qwen3-vl-plus', modelName: 'qwen3-vl-plus', toolEnabled: true },
        });
        const visionLeaf = flattenTree(inspected.find(event => event.type === 'system_prompt').result.tree)
          .find(node => node.labelKey === `umeko:${VISION_ROUTING_SOURCE_ID}`);
        assert.equal(visionLeaf, undefined, `${scenario.name} must not expose vision-routing`);

        await command({ type: 'prompt', text: `Run ${scenario.name}` });
        const sys = combinedSystemText(requests[0]);
        if (scenario.extra.globalCoordinator) {
          assert.match(sys, /<tools>[\s\S]*- super_agent:/);
          assert.match(sys, /- umeko_desktop:/);
        }
        assert.equal(sys.includes(VISION_ROUTING_PROMPT), false);
        assert.equal(sys.includes('<vision_routing>'), false);
        assert.equal(sys.includes('does not support native image/vision input'), false);
      });
    });
  }
});

test('restricted plugin prompts omit desktop-dependent Widgets on startup and refresh', async t => {
  await withBridge(t, async ({ baseInput, command, requests }) => {
    const widgetPrompts = [
      { id: 'control', text: 'Use umeko_desktop for widgets.call.' },
      { id: 'reader', text: 'Keep the reader instructions.' },
    ];
    await command({ ...baseInput, type: 'prompt', text: 'Read this', models: [{ id: 'fixture' }], model: 'fixture',
      pluginSessionPolicy: { allowedTools: ['read'], mode: 'auto' }, widgetPrompts });
    await command({ type: 'prompt', text: 'Continue', widgetPrompts });
    assert.equal(requests.length, 2);
    for (const request of requests) {
      assert.match(combinedSystemText(request), /Keep the reader instructions/);
      assert.doesNotMatch(combinedSystemText(request), /umeko_desktop|widgets\.call/);
    }
  });
});

test('Quick OCR (ocrFallback) session never receives static or dynamic vision-over-OCR prompt overrides', { timeout: 60000 }, async t => {
  await withBridge(t, async ({ baseInput, command, requests }) => {
    const models = [
      { id: 'deepseek-chat', input: ['text'], contextWindow: 128000 },
      { id: 'qwen3-vl-plus', input: ['text', 'image'], contextWindow: 128000 },
    ];
    const ocrConfig = {
      ...baseInput,
      models,
      model: 'deepseek-chat',
      cowork: { allowedTools: ['read', 'ocr_image', ANALYZE_IMAGE], skillPaths: [], subagents: [] },
      auxiliaryVision: {
        autoAnalyze: true,
        toolEnabled: true,
        ocrFallback: {
          allowed: true,
          engines: ['quick-ocr'],
          targets: [{ providerId: 'p', model: 'qwen3-vl-plus', modelName: 'qwen3-vl-plus', providerName: 'Qwen' }],
        },
      },
    };
    const inspected = await command({ ...ocrConfig, type: 'system-prompt', requestId: 'ocr-inspect', promptOperation: 'inspect' });
    const visionLeaf = flattenTree(inspected.find(event => event.type === 'system_prompt').result.tree)
      .find(node => node.labelKey === `umeko:${VISION_ROUTING_SOURCE_ID}`);
    assert.equal(visionLeaf, undefined, 'Quick OCR session must not expose vision-over-OCR prompt section');

    await command({ type: 'prompt', text: 'Run local OCR workflow' });
    const ocrSystem = combinedSystemText(requests[0]);
    assert.equal(ocrSystem.includes(VISION_ROUTING_PROMPT), false);
    assert.equal(ocrSystem.includes('<vision_routing>'), false);
    assert.equal(ocrSystem.includes('does not support native image/vision input'), false);
  });
});
