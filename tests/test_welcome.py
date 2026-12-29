"""Первый запуск в чате без реальных ключей, запросов поставщикам и генерации."""

from datetime import timedelta
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SKILL = Path(".agents/skills/jebiga")
with patch.object(sys, "path", [str(ROOT / SKILL / "scripts"), *sys.path]):
    import connections
    import local_catalog
    import model_catalog as catalog
    import resources
    import runtime
    import vault
    import welcome

TOKEN = "not-a-real-secret"
FREE = {"prompt": "0", "completion": "0.00000", "request": "0"}
MODEL = "example/reader:free"


class WelcomeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)
        self.state = self.project / ".jebiga"
        self.enterContext(patch.dict(os.environ, {"OPENROUTER_API_KEY": TOKEN, "CODEX_THREAD_ID": "sample"}))
        self.local = self.enterContext(patch.object(connections, "local_models", return_value=None))
        self.ollama = self.enterContext(patch.object(local_catalog, "probe", return_value=("refused", [])))
        self.enterContext(patch.object(local_catalog, "scan", return_value=[]))
        self.enterContext(patch.object(local_catalog, "files", return_value=[]))
        self.read = self.enterContext(patch.object(catalog, "read", side_effect=AssertionError))
        self.enterContext(patch.object(catalog, "public", side_effect=AssertionError))

    def connect(self, provider="openrouter", **options):
        args = dict(action="connect", provider=provider, account="work", region=None,
                    allow_external=True, new_key=False)
        return resources.manage(self.state, ROOT, SimpleNamespace(**(args | options)))

    def account(self, *extra):
        self.read.side_effect = None
        self.read.return_value = json.dumps({"data": [dict(id=MODEL, pricing=FREE, reasoning={
            "supported_efforts": ["high", "low"]}), *extra]})

    def test_language_then_choice_in_standalone_chat(self):
        def cli(*args):
            return json.loads(subprocess.check_output([sys.executable, "-B", SKILL / "scripts/jebiga.py", *args],
                                                      cwd=self.project, text=True))
        out = subprocess.check_output([sys.executable, ROOT / "install.py", "--core", "--chat", self.project], text=True)
        self.assertNotIn("runtime setup", out)
        before_language = cli("runtime", "welcome", "--continue")
        self.assertTrue(before_language["prompt"])
        self.assertNotIn("question", before_language)
        self.assertFalse((self.state / "welcome.done").exists())
        cli("language", "ru")
        report = cli("runtime", "welcome")
        self.assertEqual(report["language"], "ru")
        self.assertTrue(report["show"])
        self.assertEqual(report["options"], ["continue", "connect"])
        self.assertEqual(report["question"], {
            "title": "Как вы хотите продолжить работу в JEBIGA?",
            "options": ["Продолжить с текущим набором моделей", "Подключить и проверить другие модели"],
        })
        self.assertEqual(report["zero_rate"], [])
        self.assertNotIn(TOKEN, json.dumps(report))
        self.assertEqual(cli("runtime", "welcome")["question"], report["question"])
        self.assertFalse((self.state / "welcome.done").exists())
        done = cli("runtime", "welcome", "--continue")
        self.assertFalse(done["show"])
        self.assertNotIn("question", done)
        self.assertFalse(cli("runtime", "welcome")["show"])
        self.assertEqual(cli("runtime", "welcome", "--again")["question"], report["question"])
        self.assertFalse((self.state / "tasks").exists())
        self.assertFalse((self.state / resources.FILE).exists())
        (self.state / "welcome.done").unlink()
        (self.state / "tasks/JEBIGA-001").mkdir(parents=True)
        self.assertFalse(cli("runtime", "welcome")["show"])

    def test_choice_covers_all_connections_without_authorizing_them(self):
        before = welcome.overview(self.state, ROOT, language="ru")
        self.account()
        self.connect()
        self.read.reset_mock()
        after = welcome.overview(self.state, ROOT, language="ru-RU")
        self.assertGreater(len(after["available"]), len(before["available"]))
        self.assertEqual(after["question"], before["question"])
        self.assertEqual(after["options"], ["continue", "connect"])
        self.assertFalse((self.state / "welcome.done").exists())
        self.assertFalse(after["generation_tested"])
        self.read.assert_not_called()
        english = welcome.model_choice("en-US")
        self.assertEqual(english["options"], after["options"])
        self.assertIn("current set of models", english["question"]["options"][0])

    def test_local_metadata_only_and_no_key_lookup(self):
        self.ollama.return_value = ("listed", ["sample", "unreachable", "sample"])
        def describe(source, request, timeout):
            self.assertEqual(request["action"], "describe")
            self.assertLessEqual(timeout, 5)
            if request["model"] == "unreachable":
                raise ValueError()
            return dict(available=True, adapter="ollama", model="sample", version="0.2.0",
                        delivery="local", engine="sample/digest", tools=[])
        with patch.object(runtime, "invoke", side_effect=describe), patch.object(connections, "get_key",
                                                                               side_effect=AssertionError):
            report = welcome.overview(self.state, ROOT)
        self.assertEqual(report["local"], ["sample"])
        self.assertFalse(report["local_complete"])
        self.assertFalse(report["generation_tested"])
        self.assertFalse(self.state.exists())

    def test_price_needs_all_text_components_and_tiers(self):
        clean = catalog.price(FREE, catalog.ROUTER)
        self.assertTrue(welcome.zero_rate(clean))
        for key in ("request", "internal_reasoning", "input_cache_read", "input_cache_write", "completion", "prompt"):
            tier = dict(min_prompt_tokens=1, **{key: "0.000001"})
            self.assertFalse(welcome.zero_rate(catalog.price(dict(FREE, overrides=[tier]), catalog.ROUTER)))
        for rate in [None, {}, dict(clean, per_call=None), dict(clean, gap="check"), dict(clean, per_million={})]:
            self.assertFalse(welcome.zero_rate(rate))

    def test_catalog_is_not_access_and_secrets_are_not_reported(self):
        self.account(dict(id="other/text:free", pricing=dict(FREE, request="1")), dict(id="other/unknown"))
        self.connect()
        self.assertEqual(self.read.call_count, 1)
        self.assertEqual(self.read.call_args.args[1], "/api/v1/models/user")
        self.read.reset_mock()
        with patch.object(connections, "get_key", side_effect=AssertionError):
            report = welcome.overview(self.state, ROOT)
        self.read.assert_not_called()
        self.assertEqual(report["zero_rate"], [dict(provider="openrouter", model=MODEL)])
        self.assertEqual(len(report["other"]), 2)
        self.assertNotIn(TOKEN, (self.state / resources.FILE).read_text())
        for word in (TOKEN, "API_KEY", "credential", "runtime", "python3"):
            self.assertNotIn(word, json.dumps(report))
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": ""}):
            self.assertFalse(welcome.overview(self.state, ROOT)["zero_rate"])
        with patch.object(resources, "clock", return_value=resources.clock() + timedelta(days=2)):
            self.assertEqual(welcome.overview(self.state, ROOT)["registry"], "expired")
        data = resources.load(self.state)
        for profile in data["profiles"].values():
            runtime.save(runtime.blocked(self.state, profile), {"failed": True})
        self.assertFalse(welcome.overview(self.state, ROOT)["zero_rate"])
        runtime.save(self.state / resources.FILE, dict(data, accounts={}, public=data["accounts"], profiles={}))
        self.assertFalse(welcome.overview(self.state, ROOT)["zero_rate"])

    def test_consent_and_no_replacement_or_other_providers(self):
        with patch.object(vault, "window", side_effect=AssertionError):
            with self.assertRaises(ValueError):
                self.connect(allow_external=False, new_key=True)
        self.read.assert_not_called()
        self.account()
        self.connect()
        before = resources.load(self.state)
        with self.assertRaises(ValueError):
            self.connect()
        self.assertEqual(self.read.call_count, 1)
        self.read.side_effect = AssertionError
        with self.assertRaises(ValueError):
            self.connect("ollama", allow_external=False)
        self.assertEqual(resources.load(self.state), before)
        self.local.return_value = ["local"]
        with patch.object(runtime, "describe", return_value=dict(model="local", adapter="ollama", engine="test",
                                                                version="0.2.0", delivery="local", tools=[])):
            self.connect("ollama", allow_external=False)
        after = resources.load(self.state)
        self.assertEqual(set(after["accounts"]), {"ollama", "openrouter"})
        self.assertEqual(before["next_check"], after["next_check"])
        self.assertTrue(before["profiles"].items() <= after["profiles"].items())
        self.assertFalse(after["settings"]["public"])

    def test_window_cancel_and_secret_not_in_arguments(self):
        with patch.object(sys, "platform", "darwin"), patch.object(vault.subprocess, "run") as dialog, \
                patch.object(vault, "store_key", return_value="keychain:work") as store:
            dialog.return_value = SimpleNamespace(returncode=1, stdout=b"")
            with self.assertRaises(ValueError):
                self.connect(new_key=True)
            self.read.assert_not_called()
            store.assert_not_called()
            self.assertFalse(self.state.exists())
            dialog.return_value = SimpleNamespace(returncode=0, stdout=(TOKEN + "\n").encode())
            self.assertEqual(vault.window("openrouter", "work"), "keychain:work")
            store.assert_called_once_with("openrouter", "work", TOKEN)
            self.assertNotIn(TOKEN, str(dialog.call_args))
