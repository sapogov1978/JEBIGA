"""Проверяет четыре списка первого запуска без реальных аккаунтов, служб и ключей."""

from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = Path(".agents/skills/jebiga/scripts")
with patch.object(sys, "path", [str(ROOT / SCRIPTS), *sys.path]):
    import connections
    import local_catalog
    import model_catalog
    import offers
    import resources
    import runtime
    import welcome


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.root = self.base / ".jebiga"
        self.root.mkdir()
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.base), "CODEX_THREAD_ID": "a"}, clear=True))
        self.enterContext(patch.object(connections, "get_key", side_effect=AssertionError))
        self.now = resources.clock()

    def test_no_credentials_no_external_network_four_sections(self):
        with patch.object(model_catalog, "read", side_effect=AssertionError), \
                patch.object(local_catalog, "probe", return_value=("refused", [])):
            info = welcome.overview(self.root, ROOT, full=True)
        self.assertEqual(info["available"], [{"host": "codex", "status": "current_chat"}])
        self.assertEqual(info["local_candidates"], [])
        self.assertTrue(info["offers"]["reference_only"])
        free, paid = (info["offers"][key]["models"] for key in ("free", "paid"))
        self.assertEqual({m["provider"] for m in free}, {"openrouter", "gemini"})
        self.assertTrue(all(m["tariff"]["currency"] == "USD" for m in paid))
        self.assertGreater(len(paid), 0)
        self.assertFalse(list(self.root.iterdir()))

    def test_refresh_does_not_use_registry_or_credentials(self):
        (self.root / resources.FILE).write_text("unreadable")
        def read(host, path, headers=None):
            self.assertFalse(headers)
            if host != "openrouter.ai":
                raise OSError()
            return json.dumps({"data": [dict(id="sample/zero", pricing=dict(prompt=0, completion=0)),
                                        dict(id="sample/paid:free", pricing=dict(prompt=0, completion=0, request="1"))]})
        args = SimpleNamespace(action="offers", provider="openrouter", refresh=True, full=True)
        with patch.object(model_catalog, "read", side_effect=read), \
                patch.object(resources, "clock", return_value=self.now + timedelta(days=1)):
            view = resources.manage(self.root, ROOT, args)
        self.assertEqual(set(view["refresh_failed"]), {"litellm", "gemini_pricing"})
        self.assertEqual([r["model"] for r in view["free"]["models"]], ["sample/zero"])
        self.assertEqual(view["paid"]["models"][0]["tariff"]["per_call"], "1")
        self.assertEqual((self.root / resources.FILE).read_text(), "unreadable")

    def test_only_active_supported_routes_and_full_prices(self):
        rate = model_catalog.price({"prompt": "0", "completion": "0"}, model_catalog.ROUTER)
        row = dict(provider="openrouter", model="sample/a", tariff=rate)
        self.assertEqual(offers.offer("openrouter", row, self.now)[0], "free")
        for other in (dict(row, model="openrouter/free"), dict(row, model="a bad name"),
                      dict(row, tariff=dict(rate, gap="unknown")), dict(row, tariff=None),
                      dict(row, expires=self.now.isoformat()), dict(row, tariff=dict(rate, source="other"))):
            self.assertIsNone(offers.offer("openrouter", other, self.now))
        new = dict(rate, tiers={"1000":dict(rate, per_call="0.01")})
        self.assertEqual(offers.offer("openrouter", dict(row, tariff=new), self.now)[0], "paid")
        self.assertIsNone(offers.offer("litellm", dict(row, provider="gemini", model="sample",
                                                      tariff=dict(rate, source=model_catalog.LITE)), self.now))

    def test_conflicting_alias_prices_do_not_depend_on_source_order(self):
        item = dict(litellm_provider="gemini", mode="chat", input_cost_per_token=0, output_cost_per_token=0)
        rows = {"gemini/sample": item, "sample": dict(item, output_cost_per_token=0.000001)}
        for data in [rows, dict(reversed(list(rows.items())))]:
            record = model_catalog.direct(data)["gemini"]["sample"]
            self.assertIn("gap", record["tariff"])
            self.assertIsNone(offers.offer("litellm", record, self.now))
        a = dict(id="lab/chat", pricing={"prompt": "0", "completion": "0"})
        b = dict(a, pricing={"prompt": "0", "completion": "1"})
        row = model_catalog.router({"data": [a, b, a]})["lab/chat"]
        self.assertIsNone(offers.offer("openrouter", row, self.now))

    def test_google_prices_require_two_free_text_rows_in_standard_table(self):
        html = "\n## Example {#gemini-test}\n[`gemini-test`]\nStandard\n<table>"
        html += "<tr><th>Feature</th><th>Free Tier</th><th>Paid</th></tr>"
        for key in ("Input price", "Output price (including thinking tokens)"):
            html += f"<tr><td>{key}</td><td>Free of charge</td><td>$1</td></tr>"
        text = html + "</table>"
        self.assertTrue(model_catalog.gemini_free(text)["gemini-test"]["free_tier"])
        for changed in (text.replace("Standard", "Batch"), text.replace("Free of charge", "Paid", 1),
                        text.replace("Free Tier", "Paid Tier"), text.replace("Output price", "Grounding")):
            with self.assertRaises(ValueError):
                model_catalog.gemini_free(changed)

    def test_local_model_files_are_not_active(self):
        for path in [".lmstudio/models/vendor/first/weights.gguf",
                     ".cache/huggingface/hub/models--org--second/snapshots/main/one.safetensors",
                     ".ollama/models/manifests/registry.ollama.ai/library/third/latest",
                     ".ollama/models/manifests/registry.ollama.ai/library/omit/cloud",
                     ".cache/huggingface/hub/models--org--none/snapshots/main/config.json"]:
            file = self.base / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("test")
        with patch.object(local_catalog, "probe", return_value=("refused", [])):
            report = welcome.overview(self.root, ROOT)
        self.assertEqual(len(report["available"]), 1)
        candidates = report["local_candidates"]
        self.assertEqual({item["model"] for item in candidates}, {"vendor/first", "org/second", "third:latest"})
        self.assertEqual({item["status"] for item in candidates}, {"files_only"})
        self.assertNotIn(str(self.base), json.dumps(report))

    def test_local_addresses_are_bounded_and_do_not_follow_redirects(self):
        with patch.dict(os.environ, {"OPENAI_BASE_URL":"http://example.invalid:16234",
                                    "OLLAMA_HOST":"127.0.0.1:16255", "JEBIGA_LOCAL_PORTS":"15001,80,65536,invalid"}):
            self.assertEqual(set(local_catalog.ports()), set(local_catalog.PORTS) | {15001, 16255})
        with patch.object(local_catalog, "HTTPConnection") as client:
            response = client.return_value.getresponse.return_value
            response.status = 302
            self.assertEqual(local_catalog.probe(12434), ("no_catalog", []))
            client.assert_called_once_with("127.0.0.1", 12434, timeout=1)
            client.return_value.request.assert_called_once_with("GET", "/engines/v1/models")
            response.status = 401
            self.assertEqual(local_catalog.probe(8000), ("auth_required", []))
            response.status = 200
            response.read.return_value = b'{"data":[{"id":"remote","remote_host":"x"},{"id":"test"}]}'
            self.assertEqual(local_catalog.probe(1234), ("listed", ["test"]))
            response.read.return_value = b'{"data":[]}'
            self.assertEqual(local_catalog.probe(8080), ("empty", []))
            response.read.return_value = b'invalid'
            self.assertEqual(local_catalog.probe(9931), ("invalid", []))

    def test_installed_chat_to_profile_and_mock_response(self):
        requests = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, data):
                content = json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            def do_GET(self):
                requests.append((self.path, self.headers.get("Authorization")))
                self.reply(dict(data=[dict(id="lab/chat")]))

            def do_POST(self):
                requests.append((self.path, self.headers.get("Authorization")))
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.reply(dict(model=body["model"], choices=[dict(finish_reason="stop",
                                message=dict(role="assistant", content="ok"))], usage={"completion_tokens": 1}))

        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        port = str(server.server_port)
        env = dict(os.environ, JEBIGA_LOCAL_PORTS=port)
        def cli(*args, fail=False):
            result = subprocess.run([sys.executable, "-B", self.base / SCRIPTS / "jebiga.py", *args], cwd=self.base,
                                    env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode == 0, not fail, result.stderr)
            return json.loads(result.stdout) if not fail else None

        self.root.rmdir()
        subprocess.run([sys.executable, ROOT / "install.py", "--core", "--chat", self.base],
                       check=True, stdout=subprocess.DEVNULL)
        self.assertIsNone(cli("runtime", "welcome")["language"])
        self.assertFalse(requests)
        cli("language", "ru")
        prompt = cli("runtime", "welcome")
        self.assertIn("lab/chat", [m["model"] for m in prompt["local_candidates"]])
        cli("runtime", "connect", "loopback", "--port", port, fail=True)
        self.assertFalse((self.root / resources.FILE).exists())
        for answer in ("2", "loopback", port):
            prompt = cli("runtime", "welcome", "--question-id", prompt["question_id"], "--answer", answer)
        self.assertIn("127.0.0.1:" + port, prompt["text"])
        self.assertFalse((self.root / resources.FILE).exists())
        connected = cli("runtime", "welcome", "--question-id", prompt["question_id"], "--answer", "1")
        self.assertEqual(connected["connection"], dict(provider="loopback", models=1, generation_tested=False))
        report = cli("runtime", "welcome", "--again")
        self.assertIn("lab/chat", [m.get("model") for m in report["available"]])
        self.assertNotIn("lab/chat", [m["model"] for m in report["local_candidates"]])
        self.assertEqual(set(requests), {("/v1/models", None)})
        data = resources.load(self.root)
        config, source = runtime.read_profile(self.root, next(iter(data["profiles"])))
        runtime.verify(self.root, config, source)
        task = self.root / "tasks" / "JEBIGA-001"
        task.mkdir(parents=True)
        reply = runtime.dispatch(task, "sample", config, source, "test", "example", {})
        self.assertEqual(reply["result"], "ok")
        self.assertEqual(requests[-1], ("/v1/chat/completions", None))
        with self.assertRaises(ValueError):
            connections.validate(dict(config, port=443), self.root)
