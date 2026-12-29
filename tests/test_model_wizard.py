"""Текстовый мастер, восстановление шага и подтверждение доступа без реальных ключей."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SKILL = Path(".agents/skills/jebiga")
with patch.object(sys, "path", [str(ROOT / SKILL / "scripts"), *sys.path]):
    import connections
    import local_catalog
    import model_catalog
    import model_wizard as wizard
    import resources
    import vault


class WizardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / ".jebiga"
        self.state = self.root / wizard.FILE
        self.enterContext(patch.object(local_catalog, "probe", return_value=("refused", [])))
        self.enterContext(patch.object(local_catalog, "scan", return_value=[]))
        self.enterContext(patch.object(local_catalog, "files", return_value=[]))
        self.enterContext(patch.object(model_catalog, "public", side_effect=AssertionError))
        self.read = self.enterContext(patch.object(model_catalog, "read", side_effect=AssertionError))
        self.get = self.enterContext(patch.object(connections, "get_key", side_effect=AssertionError))
        self.window = self.enterContext(patch.object(vault, "window", side_effect=AssertionError))

    def show(self, **options):
        view = wizard.advance(self.root, ROOT, options.pop("language", "ru"), **options)
        if view["show"]:
            self.assertIn(view["question"]["title"], view["text"])
            self.assertEqual(len(view["options"]), len(view["question"]["options"]))
            for n, label in enumerate(view["question"]["options"], 1):
                self.assertIn(f"{n}. {label}", view["text"])
        return view

    def reply(self, view, answer):
        return self.show(answer=answer, question_id=view["question_id"], language=view["language"])

    def go(self, *answers):
        view = self.show()
        for value in answers:
            view = self.reply(view, value)
        return view

    def test_text_only_resume_back_cancel_and_replay(self):
        start = self.show()
        self.assertIn("1. Продолжить с текущим набором моделей", start["text"])
        self.assertIn("2. Подключить и проверить другие модели", start["text"])
        self.assertEqual(self.show()["question_id"], start["question_id"])
        select = self.reply(start, "2")
        self.assertEqual(self.reply(start, "2")["step"], "provider")
        self.assertEqual(self.show()["question"], select["question"])
        access = self.reply(select, "Google Gemini")
        self.assertEqual(access, self.show())
        self.assertEqual(self.reply(access, "help")["step"], "help")
        again = self.go("Назад")
        self.assertEqual(again["step"], "access")
        self.assertNotEqual(again["question_id"], access["question_id"])
        self.assertEqual(self.reply(again, "отмена")["step"], "overview")
        self.assertFalse((self.root / "welcome.done").exists())
        self.assertFalse((self.root / resources.FILE).exists())
        self.assertEqual(self.go("1"), {"language": "ru", "show": False})
        self.assertFalse(self.state.exists())
        self.assertFalse(self.reply(start, "connect")["show"])
        self.assertTrue(self.show(again=True)["show"])
        self.assertFalse((self.root / "tasks").exists())

    def test_invalid_stale_or_missing_answer_cannot_grant_consent(self):
        account = self.go("2", "2")
        check = self.reply(account, "new_personal")
        self.assertIn("Google Gemini", check["text"])
        self.assertIn("личный", check["text"])
        self.assertEqual(self.show(), check)
        with self.assertRaises(ValueError):
            self.show(proceed=True)
        for value in ("", "да", "поясните", "12", "sample-invalid-token", "1 и 2", "continue"):
            invalid = self.reply(check, value)
            self.assertEqual(invalid["question_id"], check["question_id"])
            self.assertNotIn("sample-invalid-token", json.dumps(invalid))
        self.assertNotIn("sample-invalid-token", self.state.read_text())
        self.assertEqual(self.reply(account, "1")["step"], "confirm")
        self.assertEqual(self.show(answer="1")["step"], "confirm")
        self.show(again=True)
        self.assertEqual(self.reply(check, "1")["step"], "overview")
        self.window.assert_not_called()
        self.read.assert_not_called()
        self.get.assert_not_called()

    def test_gemini_personal_access_and_idempotent_confirmation(self):
        for action in ("personal", "new_personal"):
            with self.subTest(action=action), tempfile.TemporaryDirectory() as folder, \
                    patch.dict(os.environ, {"GEMINI_API_KEY": "fake-work-access"}):
                self.root = Path(folder) / ".jebiga"
                self.window.reset_mock()
                self.window.side_effect = None
                self.window.return_value = "keychain:personal" if sys.platform == "darwin" else "vault:personal"
                self.get.reset_mock()
                self.get.side_effect = None
                self.get.return_value = "fake-private-access"
                self.read.reset_mock()
                self.read.side_effect = None
                self.read.return_value = json.dumps({"models": [
                    {"name": "models/gemini-example", "supportedGenerationMethods": ["generateContent"]}]})
                check = self.go("connect", "gemini", action)
                self.window.assert_not_called()
                self.get.assert_not_called()
                self.read.assert_not_called()
                report = self.reply(check, "1")
                self.assertEqual(report["connection"], dict(provider="gemini", models=1, generation_tested=False))
                self.assertEqual(report["step"], "overview")
                self.assertEqual(self.reply(check, "1")["question_id"], report["question_id"])
                self.assertEqual(self.go("2", "gemini")["step"], "provider")
                self.assertEqual(self.window.call_count, int(action.startswith("new")))
                if self.window.called:
                    self.window.assert_called_once_with("gemini", "personal")
                self.assertEqual(self.get.call_args.args[0]["credential"], self.window.return_value)
                self.assertEqual(self.read.call_count, 1)
                host, path, headers = self.read.call_args.args
                self.assertEqual((host, path), model_catalog.LISTS["gemini"])
                self.assertEqual(headers["x-goog-api-key"], "fake-private-access")
                for secret in ("fake-private-access", "fake-work-access"):
                    self.assertNotIn(secret, json.dumps(report))
                    for file in self.root.glob("*.json"):
                        self.assertNotIn(secret, file.read_text())

    def test_error_and_interruption_do_not_repeat_key_request(self):
        check = self.go("2", "openrouter", "new_work")
        self.window.side_effect = ValueError("secret-error-details")
        failed = self.reply(check, "verify")
        self.assertIn("не добавлено", failed["text"])
        self.assertNotIn("secret-error-details", failed["text"])
        self.assertEqual(failed["step"], "access")
        self.reply(check, "1")
        self.window.assert_called_once()
        self.window.side_effect = KeyboardInterrupt
        check = self.go("new_work")
        with self.assertRaises(KeyboardInterrupt):
            self.reply(check, "1")
        self.assertEqual(self.reply(check, "1")["step"], "access")
        self.assertEqual(self.window.call_count, 2)
        self.assertFalse((self.root / resources.FILE).exists())

    def test_provider_parameters_and_local_consent(self):
        region = self.go("connect", "qwen")
        self.assertEqual(region["step"], "region")
        confirm = self.go("singapore", "configured")
        self.assertIn("Сингапур", confirm["text"])
        self.assertEqual(self.go("back", "back")["step"], "region")
        self.assertEqual(self.go("back", "loopback")["step"], "port")
        for invalid in ("127.0.0.1", "http://example.org", "80", "65536", "1024.0"):
            self.assertEqual(self.go(invalid)["step"], "port")
        with patch.object(resources, "connect", return_value=dict(provider="loopback", models=2,
                                                                  generation_tested=False)) as verify:
            step = self.go("1234")
            self.assertIn("127.0.0.1:1234", step["text"])
            verify.assert_not_called()
            self.reply(step, "verify")
            args = verify.call_args.args[2]
            self.assertEqual(args.port, 1234)
            self.assertTrue(args.allow_external)
        self.assertEqual(self.go("connect", "ollama")["step"], "confirm")
        self.assertEqual(self.go("back", "codex")["step"], "confirm")

    def test_reopen_in_existing_task_and_resume_it_without_changing_the_task(self):
        task = self.root / "tasks/JEBIGA-001/task.md"
        task.parent.mkdir(parents=True)
        task.write_text("Keep this task")
        self.assertFalse(self.show(has_task=True)["show"])
        start = self.show(again=True, has_task=True)
        self.assertEqual(start, self.show(has_task=True))
        view = self.show(answer="2", question_id=start["question_id"], has_task=True)
        self.assertEqual(view["step"], "provider")
        self.assertEqual(view, self.show(has_task=True))
        self.assertEqual(task.read_text(), "Keep this task")

    def test_malformed_state_locale_isolation_and_symlink(self):
        confirm = self.go("connect", "claude", "configured")
        for value in ("[", "[]", json.dumps(dict(schema=1, language="ru", path=["connect", "loopback", "80"],
                                                 question_id=confirm["question_id"]))):
            self.state.write_text(value)
            self.assertEqual(self.reply(confirm, "verify")["step"], "overview")
        english = self.show(language="en-US")
        self.assertIn("1. Continue with the current set of models", english["text"])
        self.assertEqual(self.reply(english, "2")["step"], "provider")
        self.assertEqual(self.show()["step"], "overview")
        self.state.unlink()
        self.state.symlink_to(self.base / "outside")
        with self.assertRaises(ValueError):
            self.show()
        self.assertFalse((self.base / "outside").exists())

    def test_interactive_cli_resumes_after_eof_and_ignores_stale_choices(self):
        subprocess.check_output([sys.executable, ROOT / "install.py", "--core", self.base])
        cmd = [sys.executable, "-B", SKILL / "scripts/jebiga.py", "runtime", "welcome"]
        def cli(*args, answers=""):
            return subprocess.check_output([*cmd, *args], input=answers, cwd=self.base, text=True)
        first = cli("--interactive", answers="ru\n2\n2\n")
        self.assertIn("Какой ключ использовать для Google Gemini?", first)
        prompt = json.loads(cli())
        self.assertEqual(cli("--text").strip(), prompt["text"])
        self.assertFalse((self.root / "project.lock").exists())
        reply = ("--answer", "personal", "--question-id", prompt["question_id"])
        check = json.loads(cli(*reply))
        self.assertEqual(json.loads(cli(*reply))["question_id"], check["question_id"])
        self.assertEqual(check["step"], "confirm")
        finish = cli("--interactive", answers="отмена\n1\n")
        self.assertIn("1. Продолжить с текущим набором моделей", finish)
        self.assertFalse(json.loads(cli())["show"])
        self.assertFalse((self.root / resources.FILE).exists())
