"""Offline-first 3-layer reasoning capability catalog, wire formats, migration & storage fast-path."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import time
import unittest

from app.model_reasoning import (
    BLOAT_KEYS,
    apply_offline_resolution,
    migrate_reasoning_data,
    normalize_reasoning,
    strip_reasoning_bloat,
)
from app.reasoning_catalog import (
    is_official_openai_host,
    normalize_model_id,
    resolve_capability,
    resolve_wire_format,
)
from app.storage import REASONING_MIGRATION_VERSION, Store

ROOT = Path(__file__).resolve().parents[1]


class ReasoningCatalogTests(unittest.TestCase):
    def test_normalize_model_id_strips_namespaces_suffixes_and_fireworks_dots(self):
        self.assertEqual(normalize_model_id("openai/gpt-6.3-astra:free"), "gpt-6.3-astra")
        self.assertEqual(normalize_model_id("accounts/fireworks/models/deepseek-r1-0528"), "deepseek-r1-0528")
        self.assertEqual(normalize_model_id("fireworks/glm-4p7"), "glm-4.7")
        self.assertEqual(normalize_model_id("anthropic/claude-sonnet-4-6@20260201"), "claude-sonnet-4-6")
        self.assertEqual(normalize_model_id("Qwen/Qwen3-235B-A22B:thinking"), "qwen3-235b-a22b:thinking")
        self.assertEqual(normalize_model_id("models/gemini-4-neon (free)"), "gemini-4-neon")
        self.assertEqual(normalize_model_id("vendor/model:cloud"), "model")

    def test_all_seven_built_in_presets_declare_valid_reasoning_metadata(self):
        presets = json.loads((ROOT / "app/provider-presets.json").read_text(encoding="utf-8"))
        self.assertEqual(len(presets), 7)
        for preset in presets:
            variants = [preset]
            if isinstance(preset.get("international"), dict) and preset["international"].get("models"):
                variants.append(preset["international"])
            for variant in variants:
                for model in variant.get("models", []):
                    upstream = model["upstream"]
                    with self.subTest(preset=preset["id"], upstream=upstream):
                        self.assertIn("reasoningLevels", model)
                        self.assertIn("reasoningFormat", model)
                        self.assertTrue(model.get("reasoningLevelsAuto", True))
                        self.assertTrue(model.get("reasoningFormatAuto", True))
                        cap = resolve_capability(upstream)
                        self.assertEqual(cap["state"], "known")
                        self.assertEqual(cap["levels"], model["reasoningLevels"])

    def test_non_reasoning_guard_vetoes_known_non_thinking_models(self):
        non_reasoning = (
            "gpt-4o",
            "gpt-4o-mini",
            "gpt-4.1",
            "gpt-3.5-turbo",
            "gpt-5-chat",
            "gpt-5-chat-latest",
            "claude-3-5-sonnet-20241022",
            "claude-3-opus-20240229",
            "qwen2.5-72b-instruct",
            "qwen3-coder-plus",
            "qwen3-235b-a22b-instruct-2507",
            "deepseek-chat",
            "deepseek-v3-241226",
            "glm-4-plus",
            "chatglm3-6b",
            "chatglm4",
            "kimi-k2",
            "grok-2-1212",
            "doubao-seed-1-6-non-reasoning",
            "text-embedding-3-large",
            "whisper-large-v3",
            "gpt-4o-mini-tts",
            "dall-e-3",
            "sora-2",
        )
        for name in non_reasoning:
            with self.subTest(model=name):
                cap = resolve_capability(name)
                self.assertEqual(cap["state"], "known")
                self.assertEqual(cap["levels"], [])

    def test_reasoning_profiles_resolve_exact_levels_and_never_leak_to_unknown_aliases(self):
        expected = {
            "o3-mini": ["low", "medium", "high"],
            "o4-mini": ["low", "medium", "high"],
            "gpt-5.4": ["low", "medium", "high", "xhigh"],
            "gpt-6.3-astra": ["low", "medium", "high", "xhigh"],
            "gpt-6.2-sol": ["low", "medium", "high", "xhigh"],
            "gpt-6.1-terra": ["low", "medium", "high", "xhigh"],
            "gpt-6-luna": ["low", "medium", "high", "xhigh"],
            "claude-sonnet-5-5": ["low", "medium", "high", "max"],
            "claude-opus-5-5": ["low", "medium", "high", "max"],
            "claude-haiku-5-5": ["low", "medium", "high"],
            "claude-sonnet-4.6": ["low", "medium", "high", "max"],
            "claude-opus-4.6": ["low", "medium", "high", "max"],
            "claude-sonnet-4.5": ["low", "medium", "high"],
            "anthropic/claude-opus-4.5": ["low", "medium", "high"],
            "claude-haiku-4.5": ["low", "medium", "high"],
            "claude-opus-4.1": ["low", "medium", "high"],
            "claude-3-7-sonnet-20250219": ["low", "medium", "high"],
            "gemini-4-neon": ["minimal", "low", "medium", "high"],
            "gemini-4-carbon": ["minimal", "low", "medium", "high"],
            "gemini-4-hydrogen": ["minimal", "low", "medium", "high"],
            "gemini-helium": ["minimal", "low", "medium", "high"],
            "gemini-2.5-flash": ["low", "medium", "high"],
            "deepseek-r1": ["high"],
            "deepseek-reasoner": ["high"],
            "deepseek-flash": ["low", "medium", "high", "max"],
            "deepseek-v4-pro": ["low", "medium", "high", "max"],
            "qwen3-235b-a22b": ["low", "medium", "high"],
            "qwq-32b": ["high"],
            "glm-5.3": ["high"],
            "glm-5-3": ["high"],
            "glm-4.7": ["high"],
            "glm-4-5": ["high"],
            "glm-4-7": ["high"],
            "k3.1-pro": ["low", "medium", "high"],
            "kimi-k2.5": ["high"],
            "kimi-for-coding": ["low", "medium", "high"],
            "MiniMax-M3.1-Flash": ["low", "medium", "high"],
            "grok-3-mini": ["low", "high"],
            "grok-4": ["low", "medium", "high"],
            "magistral-medium-latest": ["high"],
            "doubao-seed-1-6-thinking": ["low", "medium", "high"],
        }
        for name, levels in expected.items():
            with self.subTest(model=name):
                cap = resolve_capability(name)
                self.assertEqual(cap["state"], "known")
                self.assertEqual(cap["levels"], levels)

        for opaque in ("my-corp-model-v3", "ep-20261201-abcd", "custom-deployment-1", "qwen-custom-internal"):
            with self.subTest(opaque=opaque):
                cap = resolve_capability(opaque)
                self.assertEqual(cap["state"], "unknown")
                self.assertEqual(cap["levels"], [])

    def test_first_party_host_wire_profiles_and_multi_model_relay_fallback(self):
        # First-party host rules take precedence over model name.
        host_cases = [
            ("openai", "chat", "https://ark.cn-beijing.volces.com/api/v3", "ep-2026-custom", "deepseek"),
            ("openai", "chat", "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen3-max", "qwen"),
            ("openai", "chat", "https://api.deepseek.com/v1", "deepseek-v4-pro", "deepseek"),
            ("openai", "chat", "https://open.bigmodel.cn/api/paas/v4", "glm-5.3", "deepseek-switch"),
            ("openai", "chat", "https://api.z.ai/api/paas/v4", "glm-5.3", "deepseek-switch"),
            ("openai", "chat", "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-4-neon", "gemini"),
            ("openai", "chat", "https://openrouter.ai/api/v1", "anthropic/claude-sonnet-5-5", "openrouter"),
            ("anthropic", "chat", "https://openrouter.ai/api/v1", "anthropic/claude-sonnet-5-5", "anthropic-adaptive"),
            ("anthropic", "chat", "https://openrouter.ai/api/v1", "anthropic/claude-sonnet-4.5", "anthropic-budget"),
            ("anthropic", "chat", "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen3-max", "anthropic-adaptive"),
            ("anthropic", "chat", "https://api.anthropic.com", "claude-sonnet-5-5", "anthropic-adaptive"),
            ("anthropic", "chat", "https://api.anthropic.com", "claude-sonnet-4.6", "anthropic-adaptive"),
            ("anthropic", "chat", "https://api.anthropic.com", "claude-sonnet-4.5", "anthropic-budget"),
            ("anthropic", "chat", "https://api.anthropic.com", "claude-3-7-sonnet-20250219", "anthropic-budget"),
            ("openai", "responses", "https://api.openai.com/v1", "gpt-6.3-astra", "openai"),
        ]
        for api, wire, base, model, expected_fmt in host_cases:
            with self.subTest(base=base, model=model):
                res = resolve_wire_format(api, wire, base, model)
                self.assertEqual(res["state"], "known")
                self.assertEqual(res["format"], expected_fmt)

        # Multi-model relays fall back to model-family wire profiles matching the endpoint protocol.
        relay = "https://relay.example.internal/v1"
        self.assertEqual(resolve_wire_format("openai", "chat", relay, "gpt-6.3-astra")["format"], "openai")
        self.assertEqual(resolve_wire_format("openai", "chat", relay, "deepseek-v4-pro")["format"], "deepseek")
        self.assertEqual(resolve_wire_format("openai", "chat", relay, "qwen3-235b-a22b")["format"], "qwen")
        self.assertEqual(resolve_wire_format("openai", "chat", relay, "gemini-4-neon")["format"], "openai")
        self.assertEqual(resolve_wire_format("openai", "chat", relay, "glm-5.3")["format"], "deepseek-switch")
        self.assertEqual(resolve_wire_format("anthropic", "chat", relay, "qwen3-235b-a22b")["format"], "anthropic-adaptive")
        self.assertEqual(resolve_wire_format("anthropic", "chat", relay, "claude-3-7-sonnet-20250219")["format"], "anthropic-budget")
        self.assertEqual(resolve_wire_format("anthropic", "chat", relay, "claude-sonnet-4.5")["format"], "anthropic-budget")
        self.assertEqual(resolve_wire_format("anthropic", "chat", relay, "claude-sonnet-5-5")["format"], "anthropic-adaptive")

        # Unknown model on unknown relay stays unknown -> safe pass-through.
        unknown = resolve_wire_format("openai", "chat", relay, "my-corp-model-v3")
        self.assertEqual(unknown["state"], "unknown")

    def test_is_official_openai_host(self):
        self.assertTrue(is_official_openai_host("https://api.openai.com/v1"))
        self.assertTrue(is_official_openai_host("https://API.OPENAI.COM/v1/"))
        self.assertFalse(is_official_openai_host("https://ark.cn-beijing.volces.com/api/v3"))
        self.assertFalse(is_official_openai_host("https://api.openai.com.evil.example/v1"))
        self.assertFalse(is_official_openai_host("http://127.0.0.1:8080/v1"))

    def test_settings_v2_migration_strips_multimegabyte_bloat_and_preserves_manual_and_opaque_aliases(self):
        bloat_evidence = [{"level": f"lvl-{i}", "format": "openai", "raw": "x" * 2048} for i in range(60)]
        bloat_attempts = [{"format": "qwen", "accepted": True, "payload": "y" * 1024} for _ in range(30)]
        payload = {
            "providers": [
                {
                    "id": "p-corp",
                    "name": "Corp Relay",
                    "api": "openai",
                    "baseUrl": "https://relay.corp.internal/v1",
                    "key": "synthetic",
                    "models": [
                        # Known model with huge old probe bloat -> stripped & resolved cleanly offline
                        {
                            "alias": "astra",
                            "upstream": "gpt-6.3-astra",
                            "reasoningLevels": ["low", "high"],
                            "reasoningLevelsAuto": True,
                            "reasoningFormat": "openai",
                            "reasoningFormatAuto": True,
                            "reasoningDetection": {
                                "state": "known", "source": "probe", "levels": ["low", "high"],
                                "evidence": bloat_evidence, "insufficientEvidence": True, "aliases": {"medium": "high"},
                            },
                            "reasoningFormatDetection": {
                                "state": "known", "source": "probe", "format": "openai",
                                "onAttempts": bloat_attempts, "offSwitchesTried": bloat_attempts,
                                "degradingStyles": ["qwen"], "offFormat": "openai-none",
                            },
                        },
                        # Manual override -> preserved verbatim, bloat stripped
                        {
                            "alias": "manual-model",
                            "upstream": "gpt-6.3-astra",
                            "reasoningLevels": ["vendor-fast", "vendor-deep"],
                            "reasoningLevelsAuto": False,
                            "reasoningFormat": "chat-template",
                            "reasoningFormatAuto": False,
                            "reasoningDetection": {"state": "known", "evidence": bloat_evidence},
                            "reasoningFormatDetection": {"state": "known", "onAttempts": bloat_attempts},
                        },
                        # Legacy row without reasoningLevelsAuto -> preserved as manual
                        {
                            "alias": "legacy-manual",
                            "upstream": "gpt-4o",
                            "reasoningLevels": ["custom-one"],
                        },
                        # Opaque custom alias previously known -> compact {levels, format} preserved!
                        {
                            "alias": "opaque-corp",
                            "upstream": "my-corp-opaque-v9",
                            "reasoningLevels": ["low", "high"],
                            "reasoningLevelsAuto": True,
                            "reasoningFormat": "chat-template",
                            "reasoningFormatAuto": True,
                            "reasoningDetection": {
                                "state": "known", "source": "probe", "levels": ["low", "high"],
                                "evidence": bloat_evidence,
                            },
                            "reasoningFormatDetection": {
                                "state": "known", "source": "probe", "format": "chat-template",
                                "onAttempts": bloat_attempts, "offSwitchesTried": bloat_attempts,
                            },
                        },
                    ] + [
                        # 16 more bloated entries to simulate multi-MB settings.json
                        {
                            "alias": f"extra-{idx}",
                            "upstream": "deepseek-v4-pro",
                            "reasoningLevelsAuto": True,
                            "reasoningFormatAuto": True,
                            "reasoningDetection": {"state": "known", "source": "probe", "evidence": bloat_evidence},
                            "reasoningFormatDetection": {"state": "known", "source": "probe", "onAttempts": bloat_attempts},
                        }
                        for idx in range(16)
                    ],
                }
            ]
        }
        with tempfile.TemporaryDirectory(prefix="umeko-migrate-557-") as tmp:
            path = Path(tmp) / "settings.json"
            raw = json.dumps(payload)
            path.write_text(raw, encoding="utf-8")
            before_size = path.stat().st_size
            self.assertGreater(before_size, 2 * 1024 * 1024)

            store = Store(Path(tmp))
            after_size = path.stat().st_size
            self.assertEqual(store.data.get("reasoningMigrationVersion"), REASONING_MIGRATION_VERSION)
            self.assertLess(after_size, 50 * 1024, f"Expected massive shrinkage from {before_size}, got {after_size}")

            models = {m["alias"]: m for m in store.data["providers"][0]["models"]}
            # Known model resolved offline from catalog/preset
            self.assertEqual(models["astra"]["reasoningLevels"], ["low", "medium", "high", "xhigh"])
            self.assertEqual(models["astra"]["reasoningFormat"], "openai")
            # Manual override preserved
            self.assertFalse(models["manual-model"]["reasoningLevelsAuto"])
            self.assertEqual(models["manual-model"]["reasoningLevels"], ["vendor-fast", "vendor-deep"])
            self.assertFalse(models["manual-model"]["reasoningFormatAuto"])
            self.assertEqual(models["manual-model"]["reasoningFormat"], "chat-template")
            # Legacy row without reasoningLevelsAuto preserved as manual
            self.assertFalse(models["legacy-manual"]["reasoningLevelsAuto"])
            self.assertEqual(models["legacy-manual"]["reasoningLevels"], ["custom-one"])
            # Opaque custom alias retained compact {levels, format} with bloat stripped!
            self.assertEqual(models["opaque-corp"]["reasoningLevels"], ["low", "high"])
            self.assertEqual(models["opaque-corp"]["reasoningFormat"], "chat-template")
            self.assertEqual(models["opaque-corp"]["reasoningDetection"]["state"], "known")
            self.assertEqual(models["opaque-corp"]["reasoningFormatDetection"]["state"], "known")
            for row in models.values():
                for key in BLOAT_KEYS:
                    self.assertNotIn(key, row.get("reasoningDetection", {}))
                    self.assertNotIn(key, row.get("reasoningFormatDetection", {}))

    def test_normalize_reasoning_drops_phantom_levels_for_unknown_auto_model(self):
        normalized = normalize_reasoning({
            "upstream": "brand-new-opaque-alias",
            "reasoningLevels": ["low", "high"],
            "reasoningLevelsAuto": True,
        })
        self.assertTrue(normalized["reasoningLevelsAuto"])
        self.assertEqual(normalized["reasoningDetection"]["state"], "unknown")
        self.assertNotIn("reasoningLevels", normalized)

    def test_store_absorb_external_mtime_size_fast_path_skips_redundant_reads(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(prefix="umeko-store-fastpath-") as tmp:
            store = Store(Path(tmp))
            store.save()
            # Backdate mtime by 2 seconds so the 50ms racy-mtime guard is cleared.
            past = time.time() - 2.0
            os.utime(store.path, (past, past))
            st = store.path.stat()
            store._disk_stat = (st.st_ino, st.st_ctime_ns, st.st_mtime_ns, st.st_size)
            read_count = 0
            orig_read = Path.read_text

            def counting_read(self_path, *args, **kwargs):
                nonlocal read_count
                if self_path == store.path:
                    read_count += 1
                return orig_read(self_path, *args, **kwargs)

            with patch.object(Path, "read_text", counting_read):
                store._absorb_external(dict(store.data))
                store._absorb_external(dict(store.data))
            self.assertEqual(read_count, 0)

            # An atomic os.replace with identical size & backdated mtime still changes inode/ctime and is read!
            raw = store.path.read_text(encoding="utf-8")
            alt = raw.replace('"standard"', '"compact "') if '"standard"' in raw else raw
            tmp_file = store.path.with_name("settings.atomic.tmp")
            tmp_file.write_text(alt, encoding="utf-8")
            os.utime(tmp_file, (past, past))
            os.replace(tmp_file, store.path)
            with patch.object(Path, "read_text", counting_read):
                store._absorb_external(dict(store.data))
            self.assertEqual(read_count, 1)


if __name__ == "__main__":
    unittest.main()
