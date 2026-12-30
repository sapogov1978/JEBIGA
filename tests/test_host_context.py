"""Возможности чата, границы сеанса и показ подключений без запуска."""

from datetime import timedelta
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = Path(".agents/skills/jebiga/scripts")
with patch.object(sys, "path", [str(ROOT / SCRIPTS), *sys.path]):
    import connections
    import host_context
    import model_wizard
    import resources
    import runtime
    import welcome


class ChatCapabilities(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.base / ".jebiga"
        self.enterContext(patch.dict(os.environ, {"CODEX_THREAD_ID": "private-chat-id",
                                                    "PATH": str(self.base), "HOME": str(self.base)}, clear=True))
        self.cache = self.base / ".codex/models_cache.json"
        self.cache.parent.mkdir()
        self.report = dict(host="codex", independent_agents=True, agent_limit=4,
                           delegation_requires_request=True, model_override_requires_request=True,
                           overrides_require_isolation=True,
                           models={"one": dict(modes=["low", "high"], default="low", context=2000)})
        self.state = dict(schema=1, path=["connect"], language="ru", question_id="a" * 32)

    def observe(self, data):
        host_context.observe(self.root, BytesIO(json.dumps(data).encode()), runtime.save)

    def test_cache_is_not_a_launch_or_profile(self):
        data = dict(identity="private-identity", fetched_at=resources.clock().isoformat(), models=[
            dict(slug="demo", visibility="list", context_window=4096, default_reasoning_level="high",
                 supported_reasoning_levels=[dict(effort="high"), dict(effort="persistent")],
                 instructions="private-text", multi_agent_version="v2"),
            dict(slug="old", supported_efforts=["low"]), dict(slug="hidden", visibility="hidden"),
            dict(slug="hidden2", visibility="hide"), dict(slug="off", supported_in_api=False),
            dict(slug="invalid name")])
        self.cache.write_text(json.dumps(data))
        info = host_context.inspect(self.root)
        self.assertEqual(info["model_source"], "cache")
        self.assertEqual(set(info["models"]), {"demo", "old"})
        self.assertEqual(info["models"]["demo"], dict(modes=["high", "persistent"], context=4096, default="high"))
        self.assertIsNone(info["current_model"])
        self.assertIsNone(info["independent_agents"])
        self.assertNotIn("private", json.dumps(info))
        self.assertEqual(resources.codex_models()["demo"]["modes"], ["high"])
        self.assertEqual(resources.codex_models()["old"]["modes"], ["low"])
        self.assertFalse(self.root.exists())
        data["fetched_at"] = (resources.clock() - timedelta(days=2)).isoformat()
        self.cache.write_text(json.dumps(data))
        self.assertEqual(host_context.inspect(self.root)["model_source"], "stale")
        self.assertIsNone(host_context.inspect(self.root)["models"])

    def test_client_report_is_scoped_and_cannot_give_consent(self):
        self.observe(self.report)
        path = self.root / host_context.FILE
        self.assertNotIn("private-chat-id", path.read_text())
        self.assertFalse((self.root / resources.FILE).exists())
        self.assertEqual(list(runtime.profiles(self.root)), [])
        chat = host_context.inspect(self.root)
        self.assertTrue(chat["independent_agents"])
        self.assertEqual(chat["source"], "client")
        self.assertIn("4", model_wizard.chat_text(chat, True))
        with patch.dict(os.environ, {"CODEX_THREAD_ID": "other"}):
            self.assertIsNone(host_context.inspect(self.root)["independent_agents"])
        self.assertEqual(host_context.inspect(self.root), chat)
        data = json.loads(path.read_text())
        data["at"] = (resources.clock() - timedelta(hours=2)).isoformat()
        path.write_text(json.dumps(data))
        self.assertIsNone(host_context.inspect(self.root)["models"])
        self.assertFalse((self.root / model_wizard.FILE).exists())

    def test_other_clients_and_ambiguous_flags(self):
        with patch.dict(os.environ, {"CLAUDECODE": "1", "JEBIGA_SESSION_ID": "client-session"}):
            self.assertEqual(host_context.inspect(self.root)["host"], "unknown")
            self.observe(dict(host="claude", current_model="sample", independent_agents=False))
            report = host_context.inspect(self.root)
            self.assertEqual(report["host"], "claude")
            self.assertFalse(report["independent_agents"])
            self.assertIn("Claude Code", model_wizard.chat_text(report, False))
            self.assertIsNone(report["models"])
        self.assertEqual(host_context.inspect(self.root)["host"], "codex")
        with patch.dict(os.environ, {"JEBIGA_SESSION_ID": "client-session"}, clear=True):
            self.observe(dict(host="studio", models={}))
            self.assertEqual(host_context.inspect(self.root)["models"], {})
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                self.observe(dict(host="studio"))
            self.assertEqual(host_context.inspect(self.root)["host"], "unknown")

    def test_malformed_metadata_is_not_replayed(self):
        for change in (dict(host="gemini"), dict(token="private-key"), dict(independent_agents="true"),
                       dict(agent_limit=-2), dict(models={"demo": dict(instructions="private-text")}),
                       dict(models={"bad\nname": {}}), dict(models={"demo": dict(modes=["low"], default="high")}),
                       dict(models={"demo": dict(modes=["low"] * 20000)})):
            with self.subTest(fields=list(change)), self.assertRaises(ValueError):
                self.observe(dict(self.report, **change))
        self.assertFalse(self.root.exists())
        self.cache.write_text("[]")
        self.assertIsNone(host_context.inspect(self.root)["models"])
        runtime.save(self.root / host_context.FILE, {})
        self.assertEqual(host_context.inspect(self.root)["source"], "unknown")
        self.cache.write_text("no-json")
        self.assertIsNone(host_context.inspect(self.root)["models"])

    def test_provider_menu_counts_unique_active_models_and_keeps_question(self):
        self.observe(self.report)
        runtime.save(self.root / model_wizard.FILE, self.state)
        catalog = connections.providers()
        options = dict(credential="vault:personal")
        provider = "gemini"
        def profile(name, model, mode):
            return dict(name=name, model=model, adapter=provider, sha256=catalog[provider]["sha256"],
                        delivery="external", reasoning=mode, allow_external=True, **options)
        profiles = [profile("one", "m", "low"), profile("two", "m", "high"), profile("blocked", "n", "low")]
        data = dict(schema=1, settings=dict(access={provider: options}, offline=False), errors={},
                    next_check=(resources.clock() + timedelta(hours=1)).isoformat(),
                    profiles={p["name"]: p for p in profiles},
                    accounts={provider: {m: dict(model=m, provider=provider) for m in ("m", "n")}})
        runtime.save(self.root / resources.FILE, data)
        runtime.save(runtime.blocked(self.root, profiles[-1]), {})
        def menu(**args):
            return model_wizard.advance(self.root, ROOT, "ru", **args)
        with patch.object(connections, "get_key", side_effect=AssertionError), \
                patch.object(resources, "connect", side_effect=AssertionError), \
                patch.object(subprocess, "run", side_effect=AssertionError), \
                patch.object(welcome.shutil, "which", return_value="installed"):
            view = menu()
            self.assertIn("🟢 Codex — текущая среда работы", view["text"])
            self.assertIn("2. 🟢 Google Gemini — подключён, 1 модель", view["text"])
            self.assertIn("9. 🟡 Codex CLI", view["text"])
            self.assertNotIn("current_chat", view["options"])
            self.assertEqual(view["options"][8:], ["codex", "back"])
            self.assertEqual(view["question_id"], self.state["question_id"])
            for label in ("2", "Google Gemini", view["question"]["options"][1]):
                duplicate = menu(answer=label, question_id=view["question_id"])
                self.assertEqual(duplicate["question_id"], view["question_id"])
                self.assertIn("уже подключён", duplicate["text"])
            self.assertFalse(view["generation_tested"])
            data["errors"][provider] = "unavailable"
            runtime.save(self.root / resources.FILE, data)
            self.assertEqual(menu()["services"][provider]["status"], "check")
            data["next_check"] = resources.clock().isoformat()
            runtime.save(self.root / resources.FILE, data)
            self.assertIn("сведения устарели", menu()["text"])
            (self.root / resources.FILE).write_text("broken")
            self.assertEqual(menu(answer="1", question_id=view["question_id"])["registry"], "unavailable")
        self.assertEqual(json.loads((self.root / model_wizard.FILE).read_text()), self.state)

    def test_installed_core_receives_report_on_stdin_and_resumes(self):
        subprocess.check_call([sys.executable, ROOT / "install.py", "--core", "--chat", self.base],
                              stdout=subprocess.DEVNULL)
        def cli(*args, data=None):
            raw = subprocess.check_output([sys.executable, "-B", self.base / SCRIPTS / "jebiga.py", "runtime", *args],
                                          cwd=self.base, input=json.dumps(data), text=True)
            return json.loads(raw)
        self.assertIsNone(cli("welcome")["language"])
        (self.root / "language").write_text("ru\n")
        runtime.save(self.root / model_wizard.FILE, self.state)
        report = cli("host", "--observe", data=self.report)
        self.assertEqual(cli("host"), report)
        self.assertEqual(cli("discover")["current_chat"], report)
        self.assertFalse(cli("discover")["profiles"])
        step = cli("welcome")
        self.assertEqual(step["current_chat"], report)
        self.assertIn("программа не найдена", step["text"])
        self.assertEqual(step["question_id"], self.state["question_id"])
        self.assertFalse((self.root / resources.FILE).exists())
