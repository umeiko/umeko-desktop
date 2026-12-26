"""Unit and end-to-end RPC bridge tests for the experimental External Pi runtime."""
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication
from PySide6.QtTest import QTest

from app.controller import Controller
from app.desktop_preferences import DEFAULTS, normalize, validate_patch
from app.external_pi import detect_external_pi
from app.pi_runtime import node_executable

APP = QCoreApplication.instance() or QCoreApplication([])
ROOT = Path(__file__).resolve().parents[1]

MOCK_PI_JS = r'''
import { createInterface } from "node:readline";
import { writeFileSync } from "node:fs";
import { join } from "node:path";

const args = process.argv.slice(2);
if (args.includes("--version")) {
  console.log("pi 1.9.0-mock");
  process.exit(0);
}

const sessionDirIdx = args.indexOf("--session-dir");
const sessionDir = sessionDirIdx >= 0 ? args[sessionDirIdx + 1] : process.cwd();
const sessionId = "ext-session-001";
const sessionFile = join(sessionDir, sessionId + ".jsonl");
writeFileSync(sessionFile, JSON.stringify({ type: "session", version: 3, id: sessionId, cwd: process.cwd() }) + "\n");

const extIdx = args.indexOf("-e");
const extPath = extIdx >= 0 ? args[extIdx + 1] : "";
let registeredTools = {};
if (extPath) {
  const mod = await import("file://" + extPath);
  const fakePi = {
    registerTool(spec) { registeredTools[spec.name] = spec; },
    appendEntry() {},
    on() {},
    events: { on() {} },
  };
  if (typeof mod.default === "function") mod.default(fakePi);
}

const models = [
  { provider: "google-ai-ultra", id: "gemini-4-neon", name: "Gemini 4 Neon", contextWindow: 1000000, reasoning: true, input: ["text", "image"] },
  { provider: "anthropic", id: "claude-sonnet-5-5", name: "Claude Sonnet 5.5", contextWindow: 1000000, reasoning: true, input: ["text", "image"] },
];
let currentModel = models[0];
let thinkingLevel = "medium";

const emit = obj => process.stdout.write(JSON.stringify(obj) + "\n");
const rl = createInterface({ input: process.stdin, crlfDelay: Infinity });
const rpcLogPath = process.env.UMEKO_MOCK_PI_RPC_LOG || "";
const logRpc = type => {
  if (rpcLogPath) {
    try { writeFileSync(rpcLogPath, type + "\n", { flag: "a" }); } catch {}
  }
};

rl.on("line", async line => {
  const trimmed = line.trim();
  if (!trimmed) return;
  const cmd = JSON.parse(trimmed);
  logRpc(cmd.type);
  if (cmd.type === "get_state") {
    emit({ type: "response", id: cmd.id, command: "get_state", success: true, data: { model: currentModel, thinkingLevel, sessionId, sessionFile, sessionName: "External Mock Chat", isStreaming: false } });
    return;
  }
  if (cmd.type === "get_available_models") {
    const delay = Number(process.env.UMEKO_MOCK_PI_MODELS_DELAY_MS || "0");
    if (delay > 0) await new Promise(r => setTimeout(r, delay));
    emit({ type: "response", id: cmd.id, command: "get_available_models", success: true, data: { models } });
    return;
  }
  if (cmd.type === "get_available_thinking_levels") {
    const isInitial = currentModel === models[0];
    const delay = Number((isInitial ? process.env.UMEKO_MOCK_PI_INITIAL_LEVELS_DELAY_MS : "") || process.env.UMEKO_MOCK_PI_MODELS_DELAY_MS || "0");
    const levels = isInitial ? ["off", "low", "medium", "high"] : ["off", "high", "max"];
    if (delay > 0) await new Promise(r => setTimeout(r, delay));
    emit({ type: "response", id: cmd.id, command: "get_available_thinking_levels", success: true, data: levels });
    return;
  }
  if (cmd.type === "set_model") {
    const found = models.find(m => m.provider === cmd.provider && m.id === cmd.modelId);
    if (found) {
      currentModel = found;
      if (process.env.UMEKO_MOCK_PI_RESET_THINKING_ON_SET_MODEL) {
        thinkingLevel = process.env.UMEKO_MOCK_PI_RESET_THINKING_ON_SET_MODEL;
      }
    }
    emit({ type: "response", id: cmd.id, command: "set_model", success: !!found, data: currentModel });
    return;
  }
  if (cmd.type === "set_thinking_level") {
    thinkingLevel = cmd.level;
    emit({ type: "response", id: cmd.id, command: "set_thinking_level", success: true, data: { level: thinkingLevel } });
    return;
  }
  if (cmd.type === "prompt") {
    emit({ type: "response", id: cmd.id, command: "prompt", success: true });
    emit({ type: "agent_start" });
    emit({ type: "message_start", message: { role: "user", content: [{ type: "text", text: cmd.message }], timestamp: Date.now() } });
    emit({ type: "message_start", message: { role: "assistant", content: [], timestamp: Date.now() } });
    emit({ type: "message_update", assistantMessageEvent: { type: "thinking_delta", delta: "Checking Umeko host..." } });

    let controlOk = false;
    if (registeredTools.umeko_desktop) {
      emit({ type: "tool_execution_start", toolCallId: "tc-1", toolName: "umeko_desktop", args: { operation: "help" } });
      const res = await registeredTools.umeko_desktop.execute("tc-1", { operation: "help", arguments: {} });
      controlOk = !res.isError;
      emit({ type: "tool_execution_end", toolCallId: "tc-1", toolName: "umeko_desktop", result: res, isError: !!res.isError });
    }

    const reply = `External Pi (${currentModel.provider}/${currentModel.id}, thinking=${thinkingLevel}, control=${controlOk}): ${cmd.message}`;
    emit({ type: "message_update", assistantMessageEvent: { type: "text_delta", delta: reply } });
    emit({
      type: "message_end",
      message: {
        role: "assistant",
        content: [{ type: "thinking", thinking: "Checking Umeko host..." }, { type: "text", text: reply }],
        usage: { input: 120, output: 30, totalTokens: 150 },
        stopReason: "stop",
        timestamp: Date.now(),
      },
    });
    emit({ type: "agent_end", messages: [] });
  }
});
'''


def _make_mock_pi_executable(directory: Path) -> Path:
    script = directory / 'mock-pi.mjs'
    script.write_text(MOCK_PI_JS, encoding='utf-8')
    node = node_executable()
    if sys.platform == 'win32':
        wrapper = directory / 'mock-pi.cmd'
        wrapper.write_text(f'@echo off\r\n"{node}" "{script}" %*\r\n', encoding='utf-8')
        return wrapper
    wrapper = directory / 'mock-pi'
    wrapper.write_text(f'#!/bin/sh\nexec "{node}" "{script}" "$@"\n', encoding='utf-8')
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return wrapper


def _wait(predicate, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QTest.qWait(25)
        if predicate():
            return True
    return False


class ExternalPiTests(unittest.TestCase):
    def test_desktop_preferences_default_off_and_validation(self):
        self.assertFalse(DEFAULTS['externalPiEnabled'])
        self.assertEqual(DEFAULTS['externalPiPath'], '')
        self.assertEqual(normalize({})['externalPiEnabled'], False)
        self.assertEqual(normalize({'externalPiEnabled': True, 'externalPiPath': ' /usr/bin/pi '})['externalPiPath'], '/usr/bin/pi')
        self.assertEqual(validate_patch({'externalPiEnabled': True, 'externalPiPath': '/tmp/pi'})['externalPiEnabled'], True)
        with self.assertRaises(ValueError):
            validate_patch({'externalPiEnabled': 'yes'})
        with self.assertRaises(ValueError):
            validate_patch({'externalPiPath': 'bad\x00path'})

    def test_detect_and_coexisting_external_pi_rpc_roundtrip(self):
        with tempfile.TemporaryDirectory(prefix='umeko-ext-pi-') as tmp:
            base = Path(tmp).resolve()
            mock_bin = _make_mock_pi_executable(base)
            info = detect_external_pi(str(mock_bin))
            self.assertTrue(info['installed'], info)
            self.assertEqual(info['version'], '1.9.0-mock')

            with patch.dict(os.environ, {'UMEKO_DATA_DIR': str(base / 'profile')}), \
                 patch('app.provider_plugins.BundledProviders.sync', return_value=[]):
                controller = Controller(ROOT)
                try:
                    self.assertFalse(controller.activeExternalPi)
                    self.assertTrue(controller.saveDesktopSettings(json.dumps({
                        'externalPiEnabled': True,
                        'externalPiPath': str(mock_bin),
                    })))
                    self.assertTrue(_wait(lambda: controller.externalPiStatus.get('installed'), 10.0), controller.externalPiStatus)

                    # Start a coexisting External Pi session
                    controller.newExternalPiSession()
                    self.assertTrue(controller.activeExternalPi)
                    self.assertTrue(_wait(lambda: len(controller.activeExternalPiModels) == 2 and not controller.busy, 15.0),
                                    (controller.activeExternalPiModels, controller._view.phase))
                    providers = {p['id']: [m['alias'] for m in p['models']] for p in controller.activeExternalPiModels}
                    self.assertEqual(providers, {
                        'google-ai-ultra': ['gemini-4-neon'],
                        'anthropic': ['claude-sonnet-5-5'],
                    })

                    # Switch model & thinking level on External Pi
                    controller.selectModel('anthropic', 'claude-sonnet-5-5')
                    self.assertTrue(controller.setReasoningEffort('high'))
                    self.assertEqual(controller.modelSelection, {'provider': 'anthropic', 'model': 'claude-sonnet-5-5'})

                    # Send a prompt and verify streaming + umeko_desktop control roundtrip
                    self.assertTrue(controller.send('hello from umeko'))
                    self.assertTrue(_wait(lambda: not controller.busy and any(
                        m.get('role') == 'assistant' and 'hello from umeko' in m.get('text', '')
                        for m in controller._view.messages
                    ), 15.0), controller._view.messages)
                    assistant_msg = next(m for m in reversed(controller._view.messages) if m.get('role') == 'assistant')
                    self.assertIn('anthropic/claude-sonnet-5-5', assistant_msg['text'])
                    self.assertIn('thinking=high', assistant_msg['text'])
                    self.assertIn('control=true', assistant_msg['text'])
                    self.assertEqual(assistant_msg.get('thinking'), 'Checking Umeko host...')
                    self.assertTrue(any(t.get('name') == 'umeko_desktop' and t.get('state') == 'done' for t in assistant_msg.get('tools', [])))

                    ext_session_id = controller._view.id
                    self.assertTrue(ext_session_id)
                    # Verify sidebar row is tagged externalPi=True
                    ext_row = next(r for r in controller._project_rows() if r.get('id') == ext_session_id)
                    self.assertTrue(ext_row.get('externalPi'))

                    # Coexistence: creating a normal built-in session resets activeExternalPi to False
                    controller.newSession()
                    self.assertFalse(controller.activeExternalPi)
                    # Reopening the External Pi session restores activeExternalPi=True
                    controller.openSession(ext_session_id)
                    self.assertTrue(controller.activeExternalPi)
                finally:
                    controller.close()

    def test_bridge_skips_redundant_rpcs_and_fetches_catalog_in_parallel_after_ready(self):
        import subprocess
        with tempfile.TemporaryDirectory(prefix='umeko-ext-pi-fast-', ignore_cleanup_errors=True) as tmp:
            base = Path(tmp).resolve()
            mock_bin = _make_mock_pi_executable(base)
            rpc_log = base / 'rpcs.log'
            session_dir = base / 'sessions'
            session_dir.mkdir()
            env = {
                **os.environ,
                'UMEKO_MOCK_PI_RPC_LOG': str(rpc_log),
                'UMEKO_MOCK_PI_MODELS_DELAY_MS': '200',
            }
            proc = subprocess.Popen(
                [node_executable(), str(ROOT / 'runtime/external-pi-bridge.mjs')],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding='utf-8',
                env=env,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0,
            )
            try:
                proc.stdin.write(json.dumps({
                    'type': 'warm',
                    'externalPiPath': str(mock_bin),
                    'sessionDir': str(session_dir),
                    'workspace': str(base),
                    'externalProvider': 'google-ai-ultra',
                    'externalModel': 'gemini-4-neon',
                    'reasoningEffort': 'medium',
                }) + '\n')
                proc.stdin.flush()
                events = []
                ready_at = None
                full_info_at = None
                t0 = time.perf_counter()
                while True:
                    line = proc.stdout.readline()
                    if not line:
                        break
                    ev = json.loads(line)
                    events.append(ev)
                    if ev.get('type') == 'ready':
                        ready_at = (time.perf_counter() - t0) * 1000.0
                    elif ev.get('type') == 'external_pi_info' and len(ev.get('models') or []) >= 2:
                        full_info_at = (time.perf_counter() - t0) * 1000.0
                        break
                self.assertIsNotNone(ready_at, events)
                self.assertIsNotNone(full_info_at, events)
                # ready arrives BEFORE the delayed 200ms catalog RPC finishes (async after ready)!
                self.assertLess(ready_at, full_info_at)
                # Both catalog RPCs ran in parallel (~200ms), not sequentially (~400ms+).
                self.assertLess(full_info_at - ready_at, 380.0, f'Catalog RPCs appeared sequential: {full_info_at - ready_at:.1f}ms')
                rpcs = [line.strip() for line in rpc_log.read_text(encoding='utf-8').splitlines() if line.strip()]
                # Matching initial model & thinking level must skip set_model, set_thinking_level, and second get_state!
                self.assertEqual(rpcs.count('get_state'), 1, rpcs)
                self.assertEqual(rpcs.count('set_model'), 0, rpcs)
                self.assertEqual(rpcs.count('set_thinking_level'), 0, rpcs)
                self.assertIn('get_available_models', rpcs)
                self.assertIn('get_available_thinking_levels', rpcs)
            finally:
                try:
                    proc.stdin.write(json.dumps({'type': 'shutdown'}) + '\n')
                    proc.stdin.flush()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        proc.kill()

                for stream in (proc.stdin, proc.stdout, proc.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except OSError:
                            pass

    def test_bridge_guards_stale_startup_levels_and_refreshes_thinking_on_set_model(self):
        import subprocess
        with tempfile.TemporaryDirectory(prefix='umeko-ext-pi-epoch-', ignore_cleanup_errors=True) as tmp:
            base = Path(tmp).resolve()
            mock_bin = _make_mock_pi_executable(base)
            session_dir = base / 'sessions'
            session_dir.mkdir()
            env = {
                **os.environ,
                'UMEKO_MOCK_PI_INITIAL_LEVELS_DELAY_MS': '300',
                'UMEKO_MOCK_PI_MODELS_DELAY_MS': '10',
                'UMEKO_MOCK_PI_RESET_THINKING_ON_SET_MODEL': 'high',
            }
            proc = subprocess.Popen(
                [node_executable(), str(ROOT / 'runtime/external-pi-bridge.mjs')],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding='utf-8',
                env=env,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0,
            )
            try:
                proc.stdin.write(json.dumps({
                    'type': 'warm',
                    'externalPiPath': str(mock_bin),
                    'sessionDir': str(session_dir),
                    'workspace': str(base),
                    'externalProvider': 'google-ai-ultra',
                    'externalModel': 'gemini-4-neon',
                    'reasoningEffort': 'medium',
                }) + '\n')
                proc.stdin.flush()
                # Wait for ready, then immediately switch model BEFORE the 300ms startup levels settle!
                while True:
                    ev = json.loads(proc.stdout.readline())
                    if ev.get('type') == 'ready':
                        break
                proc.stdin.write(json.dumps({
                    'type': 'set_external_model',
                    'provider': 'anthropic',
                    'modelId': 'claude-sonnet-5-5',
                }) + '\n')
                proc.stdin.flush()
                infos = []
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    ev = json.loads(proc.stdout.readline())
                    if ev.get('type') == 'external_pi_info':
                        infos.append(ev)
                        # Expect both set_external_model info AND delayed startup info to arrive.
                        if len(infos) >= 2:
                            break
                self.assertGreaterEqual(len(infos), 2, infos)
                # Final info must STILL reflect claude-sonnet-5-5's levels ['off', 'high', 'max'] and thinkingLevel='high'!
                final_info = infos[-1]
                self.assertEqual(final_info.get('thinkingLevels'), ['off', 'high', 'max'])
                self.assertEqual(final_info.get('thinkingLevel'), 'high')
            finally:
                try:
                    proc.stdin.write(json.dumps({'type': 'shutdown'}) + '\n')
                    proc.stdin.flush()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                for stream in (proc.stdin, proc.stdout, proc.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except OSError:
                            pass

    def test_warm_active_pi_never_runs_detect_external_pi_synchronously_on_gui_thread(self):
        with tempfile.TemporaryDirectory(prefix='umeko-ext-pi-warm-') as tmp:
            base = Path(tmp).resolve()
            with patch.dict(os.environ, {'UMEKO_DATA_DIR': str(base / 'profile')}), \
                 patch('app.provider_plugins.BundledProviders.sync', return_value=[]):
                controller = Controller(ROOT)
                try:
                    controller._external_pi_status = {'installed': False, 'checking': False, 'customPath': ''}
                    controller._view.external_pi = True
                    controller._view.file = str(base / 'session.jsonl')
                    controller._view.process = None
                    with patch('app.external_pi.detect_external_pi',
                               side_effect=AssertionError('detect_external_pi called synchronously on GUI thread')), \
                         patch.object(controller, 'refreshExternalPi') as refresh_mock:
                        controller._warm_active_pi()
                        refresh_mock.assert_called_once()
                finally:
                    controller.close()


if __name__ == '__main__':
    unittest.main()
