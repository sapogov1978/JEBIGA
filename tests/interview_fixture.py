"""Передача работы допущенному аналитику в тестовом проекте."""

import json
from uuid import uuid4


def admit_manual(test, cli, task):
    folder = task / "team/methods/qualification"
    q = ("qualify", task.name)
    role = "jebiga_business_analyst"
    brief = ("brief", task.name, role)
    test.assertIn("Только просмотр", cli(*brief))
    cli("result", task.name, stdin="Без профиля", fail=True)
    cli(*q, "define", folder / "discovery.toml", "--catalog", folder / "competencies.toml")
    cli(*q, "candidate", "DISCOVERY", "ba1", role, "--basis", "Ведёт интервью", fail=True)
    cli("employee", "register", "ba1", role, "--manual", "--basis", "Ведёт интервью")
    cli("staff", task.name, "propose", "recruitment", role, "--employee", "ba1",
             "--stage", "Интервью", "--reason", "Доступен", "--goal", "Требования")
    cli("staff", task.name, "approve", "1", "--decision", "Согласовано")
    cli(*q, "candidate", "DISCOVERY", "ba1", "--basis", "Ведёт интервью")
    (task / "case.md").write_text("Проведите интервью.")
    cli("staff", task.name, "issue", "DISCOVERY", "ba1",
                "--issuer", "jebiga_staffing", "--case", "case.md")
    trial = cli(*q, "trial", "DISCOVERY", "ba1")
    test.assertIn("два разных ответа", trial)
    test.assertIn("requirements_interview", trial)
    cli(*brief, fail=True)
    grant = (*q, "admit", "DISCOVERY", "ba1", "--reason", "Проверены два варианта")
    cli(*grant, fail=True)
    (task / "trial.md").write_text("Выделена очередь. Вопрос о цели. Разобраны два ответа.")
    cli(*q, "record", "DISCOVERY", "ba1", "discovery", "2", "pass", "--reviewer", "jebiga_staffing",
             "--proof", "trial.md", "--observed", "Два действия", "--method", "requirements_interview")
    cli(*grant)
    test.assertIn("ba1", cli(*brief, "--work", "DISCOVERY"))
    cli("result", task.name, stdin="Допуск не заменяет согласование", fail=True)


def message(cli, task, data, sender="@ba1"):
    receipt = cli("message", task.name, "send", "--from", sender, "--to", "jebiga_project_manager",
                  "--key", "proposal-" + uuid4().hex, stdin=json.dumps(data))
    return json.dumps({"message": json.loads(receipt)["id"]})
