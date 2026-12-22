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

rl.on("line", async line => {
  const trimmed = line.trim();
  if (!trimmed) return;
  const cmd = JSON.parse(trimmed);
  if (cmd.type === "get_state") {
    emit({ type: "response", id: cmd.id, command: "get_state", success: true, data: { model: currentModel, thinkingLevel, sessionId, sessionFile, sessionName: "External Mock Chat", isStreaming: false } });
    return;
  }
  if (cmd.type === "get_available_models") {
    emit({ type: "response", id: cmd.id, command: "get_available_models", success: true, data: { models } });
    return;
  }
  if (cmd.type === "get_available_thinking_levels") {
    emit({ type: "response", id: cmd.id, command: "get_available_thinking_levels", success: true, data: ["off", "low", "medium", "high"] });
    return;
  }
  if (cmd.type === "set_model") {
    const found = models.find(m => m.provider === cmd.provider && m.id === cmd.modelId);
    if (found) currentModel = found;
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


if __name__ == '__main__':
    unittest.main()
