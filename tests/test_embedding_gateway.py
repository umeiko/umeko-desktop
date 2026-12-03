"""OpenAI embeddings route and Provider model mapping regressions."""
import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from app.gateway import Gateway, LocalServer
from app.multimodal_settings import migrate_generation_providers
from umeko_provider_sdk import current_request_cancelled


class EmbeddingGatewayTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.provider = {
            "id": "embed-provider", "api": "plugin", "name": "Embeddings",
            "generationCapabilities": ["embedding"],
            "models": [{"alias": "embed-alias", "upstream": "embed-actual"}],
        }
        self.data = {
            "providers": [self.provider],
            "selectedProvider": self.provider["id"],
            "selectedModel": "embed-alias",
        }
        self.plugins = Mock()
        self.gateway = Gateway(SimpleNamespace(directory=Path(temporary.name), data=self.data), None, self.plugins)
        self.server = LocalServer(self.gateway, 0, "fixture-key")
        self.addCleanup(self.server.close)

    def call(self, path, body=None, key="fixture-key", server=None):
        url = f"http://127.0.0.1:{(server or self.server).port}{path}"
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(url, data=data, headers={
            "Authorization": f"Bearer {key}", "Content-Type": "application/json",
        })
        try:
            response = urllib.request.urlopen(request, timeout=3)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response)

    def test_migration_preserves_embedding_aliases_and_does_not_select_them_for_chat(self):
        migrate_generation_providers(self.data)
        self.assertEqual(self.data["selectedProvider"], "")
        self.assertEqual(self.provider["models"][0]["alias"], "embed-alias")
        self.assertEqual(self.gateway.models(), [])
        with self.assertRaises(ValueError):
            self.gateway.resolve("embed-alias")
        status, body = self.call("/v1/models")
        self.assertEqual(status, 200)
        self.assertEqual([row["id"] for row in body["data"]], ["embed-alias"])

    def test_openai_route_forwards_model_and_input(self):
        def embed(*args):
            self.assertFalse(current_request_cancelled().is_set())
            return {"model": "embed-actual", "object": "list", "data": [
                {"object": "embedding", "index": 0, "embedding": "AAAAAA=="},
            ], "usage": {"prompt_tokens": 2, "total_tokens": 2}}

        self.plugins.embeddings.side_effect = embed
        status, result = self.call("/v1/embeddings", {
            "model": "embed-alias", "input": [[1, 2]], "encoding_format": "base64", "dimensions": 1,
        })
        self.assertEqual(status, 200)
        self.assertEqual(result["model"], "embed-alias")
        self.assertEqual(result["data"][0]["index"], 0)
        self.plugins.embeddings.assert_called_once_with(
            "embed-provider", "embed-actual", [[1, 2]], {"encoding_format": "base64", "dimensions": 1}
        )

    def test_rejects_invalid_input_disabled_protocol_and_bad_api_key(self):
        body = {"model": "embed-alias", "input": "example"}
        self.assertEqual(self.call("/v1/embeddings", body, key="bad")[0], 401)
        for invalid in ([1, "text"], [[True]], [], {"text": "sample"}):
            self.assertEqual(self.call("/v1/embeddings", {**body, "input": invalid})[0], 400)
        self.assertEqual(self.call("/v1/embeddings", {**body, "model": "wrong-model"})[0], 400)
        disabled = LocalServer(self.gateway, 0, "fixture-key", protocols={"openai": False, "anthropic": True})
        self.addCleanup(disabled.close)
        self.assertEqual(self.call("/v1/embeddings", body, server=disabled)[0], 404)
        self.assertEqual(self.call("/v1/models", server=disabled)[1]["data"], [])
        self.plugins.embeddings.assert_not_called()
