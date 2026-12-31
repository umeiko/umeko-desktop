import unittest
from unittest.mock import patch

from app.model_capabilities import (
    audio_input_suggestion,
    normalize_audio_input,
    normalize_model,
    normalize_video_input,
    normalize_vision,
    video_input_suggestion,
    vision_suggestion,
)
from app.provider_models import ModelWindows, classify_model_kind, fetch_available_models


class VisionTests(unittest.TestCase):
    def test_recognizes_image_models_without_enabling_every_chat_model(self):
        for name in ("kimi k3", "k3-256", "k3-256k", "k3.1-pro", "k3.1-pro-highspeed", "kimi-k2.5", "kimi-for-coding-highspeed",
                     "gpt-4o-mini", "gpt-4.1", "gpt-5.4-mini", "gpt-6.3-astra", "gpt-6.2-sol", "gpt-6.1-terra", "gpt-6-luna",
                     "claude-3-5-sonnet", "claude-sonnet-4-6",
                     "gemini-2.5-flash", "gemini-4-neon", "gemini-4-carbon", "gemini-4-hydrogen", "gemini-helium",
                     "qwen3-vl-plus", "qwen3.5-plus", "Qwen/Qwen2.5-VL-72B-Instruct",
                     "deepseek-flash", "deepseek-v4-flash-vision-exp", "zai-org/GLM-4.6V", "glm-5.3-flash"):
            with self.subTest(name=name):
                self.assertEqual(vision_suggestion(name), {"vision": True, "matched": True})
        for name in ("deepseek-v4-flash", "deepseek-reasoner", "qwen3-coder-plus", "kimi-k2", "gpt-4o-mini-tts", "glm-4.7", "glm-5.3"):
            with self.subTest(name=name):
                self.assertEqual(vision_suggestion(name), {"vision": False, "matched": True})
        for name in ("", "default", "k30", "k3-2560", "private-gateway", "my-gpt-4.11"):
            self.assertEqual(vision_suggestion(name), {"vision": False, "matched": False})

    def test_manual_choice_wins_over_model_names_and_survives_old_editor(self):
        model = {"upstream": "k3", "alias": "text-only"}
        self.assertEqual(normalize_vision(model), {"vision": True, "visionAuto": True})
        manual = {**model, "vision": False, "visionAuto": False}
        self.assertEqual(normalize_vision({"upstream": "gpt-4o"}, manual), {"vision": False, "visionAuto": False})
        self.assertEqual(normalize_vision({"upstream": "gpt-4o", "visionAuto": True}, manual), {"vision": True, "visionAuto": True})
        self.assertTrue(normalize_vision({"upstream": "private", "vision": True})["vision"])
        combined = normalize_model({**model, "contextWindow": "256K", "contextWindowAuto": False, "vision": False})
        self.assertEqual(combined, {"contextWindow": 262144, "contextWindowAuto": False, "vision": False, "visionAuto": False,
            "reasoningLevelsAuto": True, "reasoningFormat": "openai", "reasoningFormatAuto": True,
            "reasoningDetection": {"state": "unknown"}, "reasoningFormatDetection": {"state": "unknown"}})
        for bad in ({"vision": "false"}, {"visionAuto": "false"}, {"visionAuto": False}):
            with self.assertRaises(ValueError):
                normalize_vision({"upstream": "k3", **bad})

    def test_apply_patch_preserves_an_explicit_off_choice_across_model_edits(self):
        self.assertTrue(normalize_model({"upstream": "unlisted"}).get("applyPatch", True))
        old = normalize_model({"upstream": "unlisted", "applyPatch": False})
        self.assertIs(old["applyPatch"], False)
        self.assertIs(normalize_model({"upstream": "renamed"}, old)["applyPatch"], False)
        self.assertIs(normalize_model({"upstream": "renamed", "applyPatch": True}, old)["applyPatch"], True)
        with self.assertRaisesRegex(ValueError, "applyPatch"):
            normalize_model({"upstream": "unlisted", "applyPatch": "false"})


class MultimodalCapabilityTests(unittest.TestCase):
    def test_audio_input_suggestion(self):
        for name in (
            "gemini-4-neon", "gemini-4-carbon", "gemini-4-hydrogen", "gemini-helium",
            "gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-2.5-flash", "gemini-1.5-pro",
            "gpt-6.3-astra", "gpt-4o-audio-preview", "qwen3-omni", "Qwen/Qwen2.5-Omni-7B", "acme-omni-1",
        ):
            with self.subTest(name=name):
                self.assertEqual(audio_input_suggestion(name), {"audioInput": True, "matched": True})
        for name in (
            "gemini-embedding-001", "gemini-decision-2", "gemini-2.5-flash-preview-tts",
            "gemini-2.5-flash-image", "whisper-large-v3", "gpt-4o-transcribe", "dall-e-3",
            "sora-2", "veo-3", "deepseek-reasoner", "glm-5.3", "gpt-6.2-sol",
            "qwen3-omni-tts", "omni-moderation-latest",
        ):
            with self.subTest(name=name):
                self.assertEqual(audio_input_suggestion(name), {"audioInput": False, "matched": True})
        for name in ("", "default", "private-gateway"):
            with self.subTest(name=name):
                self.assertEqual(audio_input_suggestion(name), {"audioInput": False, "matched": False})

    def test_video_input_suggestion(self):
        for name in (
            "gemini-4-neon", "gemini-4-carbon", "gemini-helium",
            "gemini-3.8-flash", "gemini-2.5-pro", "gemini-1.5-flash",
            "gpt-6.3-astra", "qwen3-omni", "qwen2.5-omni-7b",
            "qwen3-vl-plus", "Qwen/Qwen2.5-VL-72B-Instruct",
        ):
            with self.subTest(name=name):
                self.assertEqual(video_input_suggestion(name), {"videoInput": True, "matched": True})
        for name in (
            "gemini-embedding-001", "gemini-decision-2", "gemini-2.5-flash-image",
            "gpt-6.2-sol", "gpt-4o-audio-preview", "deepseek-reasoner", "glm-5.3",
            "sora-2", "veo-3", "whisper-1",
        ):
            with self.subTest(name=name):
                self.assertEqual(video_input_suggestion(name), {"videoInput": False, "matched": True})
        for name in ("", "default", "private-gateway"):
            with self.subTest(name=name):
                self.assertEqual(video_input_suggestion(name), {"videoInput": False, "matched": False})

    def test_normalize_audio_and_video_input_and_backward_compat_model(self):
        self.assertEqual(normalize_audio_input({"upstream": "gemini-4-neon"}), {"audioInput": True, "audioInputAuto": True})
        self.assertEqual(normalize_video_input({"upstream": "gemini-4-neon"}), {"videoInput": True, "videoInputAuto": True})
        manual_audio = {"upstream": "gemini-4-neon", "audioInput": False, "audioInputAuto": False}
        self.assertEqual(normalize_audio_input({"upstream": "gpt-6.3-astra"}, manual_audio), {"audioInput": False, "audioInputAuto": False})
        self.assertEqual(normalize_audio_input({"upstream": "gpt-6.3-astra", "audioInputAuto": True}, manual_audio), {"audioInput": True, "audioInputAuto": True})
        manual_video = {"upstream": "gemini-4-neon", "videoInput": False, "videoInputAuto": False}
        self.assertEqual(normalize_video_input({"upstream": "gpt-6.3-astra"}, manual_video), {"videoInput": False, "videoInputAuto": False})
        self.assertEqual(normalize_video_input({"upstream": "gpt-6.3-astra", "videoInputAuto": True}, manual_video), {"videoInput": True, "videoInputAuto": True})
        for bad in ({"audioInput": "true"}, {"audioInputAuto": "false"}, {"audioInputAuto": False}):
            with self.assertRaises(ValueError):
                normalize_audio_input({"upstream": "gemini-4-neon", **bad})
        for bad in ({"videoInput": "true"}, {"videoInputAuto": "false"}, {"videoInputAuto": False}):
            with self.assertRaises(ValueError):
                normalize_video_input({"upstream": "gemini-4-neon", **bad})
        # normalize_model includes audio/video keys only when present in model or previous.
        plain = normalize_model({"upstream": "gemini-4-neon"})
        self.assertNotIn("audioInput", plain)
        self.assertNotIn("videoInput", plain)
        with_media = normalize_model({"upstream": "gemini-4-neon", "audioInput": True, "audioInputAuto": False, "videoInput": True, "videoInputAuto": False})
        self.assertEqual(with_media["audioInput"], True)
        self.assertEqual(with_media["audioInputAuto"], False)
        self.assertEqual(with_media["videoInput"], True)
        self.assertEqual(with_media["videoInputAuto"], False)


class ProviderModelClassificationTests(unittest.TestCase):
    def test_classify_model_kind(self):
        cases = {
            "gemini-4-neon": "chat",
            "models/gemini-4-neon": "chat",
            "gpt-6.3-astra": "chat",
            "k3.1-pro": "chat",
            "text-embedding-3-large": "embedding",
            "bge-m3": "embedding",
            "gemini-embedding-001": "embedding",
            "gemini-decision-2": "decision",
            "gemini-decision-1": "decision",
            "gpt-image-1": "image",
            "dall-e-3": "image",
            "imagen-4": "image",
            "seedream-3.0": "image",
            "qwen-image-plus": "image",
            "gemini-2.5-flash-image-preview": "image",
            "gemini-2.5-flash-image": "image",
            "sora-2": "video",
            "veo-3": "video",
            "wanx-video-1": "video",
            "seedance-1": "video",
            "gpt-4o-mini-tts": "speech",
            "speech-02": "speech",
            "speech-to-text-1": "transcription",
            "whisper-large-v3": "transcription",
            "gpt-4o-transcribe": "transcription",
            "qwen-asr-turbo": "transcription",
            "omni-moderation-latest": "other",
            "bge-reranker-v2": "other",
            "babbage-002": "other",
            "davinci-002": "other",
            "gpt-4o-realtime-preview": "other",
            "gemini-live-2.5-flash": "other",
            "aqa": "other",
            "gemini-robotics-er-1.5": "other",
            "computer-use-preview": "other",
        }
        for model_id, expected in cases.items():
            with self.subTest(model_id=model_id):
                self.assertEqual(classify_model_kind(model_id), expected)

    def test_fetch_available_models_filters_dedups_and_orders(self):
        windows = ModelWindows()
        windows["models/gemini-4-neon"] = None
        windows["gemini-4-neon"] = 1048576
        windows["models/gemini-3.8-flash"] = 1048576
        windows["models/gemini-2.5-pro"] = 1048576
        windows["models/gemini-embedding-001"] = 8192
        windows["models/gemini-decision-2"] = None
        windows["models/gemini-live-2.5-flash"] = None
        windows["models/veo-3"] = None
        provider = {"api": "openai", "baseUrl": "https://example.com/v1", "key": "k"}
        with patch("app.provider_models.fetch_model_windows", return_value=windows) as mock_fetch:
            chat = fetch_available_models(provider, kind="chat", timeout=6, preset_order=["gemini-3.8-flash"])
            mock_fetch.assert_called_once_with(provider, request_headers=None, timeout=6)
        self.assertEqual([m["upstream"] for m in chat], ["gemini-3.8-flash", "gemini-4-neon", "gemini-2.5-pro"])
        self.assertEqual(chat[1], {
            "upstream": "gemini-4-neon",
            "contextWindow": 1048576,
            "contextWindowAuto": True,
            "providerContextWindow": 1048576,
            "vision": True,
            "visionAuto": True,
            "audioInput": True,
            "audioInputAuto": True,
            "videoInput": True,
            "videoInputAuto": True,
        })
        with patch("app.provider_models.fetch_model_windows", return_value=windows):
            embeddings = fetch_available_models(provider, kind="embedding")
            decisions = fetch_available_models(provider, kind="decision")
            all_models = fetch_available_models(provider, kind="all")
        self.assertEqual(embeddings, [{"id": "gemini-embedding-001", "upstream": "gemini-embedding-001"}])
        self.assertEqual(decisions, [{"id": "gemini-decision-2", "upstream": "gemini-decision-2"}])
        self.assertNotIn("gemini-live-2.5-flash", [m["upstream"] for m in all_models])
        self.assertIn("veo-3", [m["upstream"] for m in all_models])
