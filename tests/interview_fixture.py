"""Локальный адаптер для проверки полномочий постоянного аналитика."""

import json
from uuid import uuid4


def register_principal(cli, task, mode="max", access=True):
    adapter = task / "reader.py"
    adapter.write_text("""
import json, sys
r = json.load(sys.stdin)
reply = dict(api=1, model=r["model"])
if "reasoning" in r:
    reply["reasoning"] = r["reasoning"]
if r["action"] == "describe":
    reply.update(adapter="reader", engine="test", version="1.0.0", available=True, delivery="local", tools=[])
else:
    assert "requirements_interview" in r["instructions"]
    body = r["context"]
    reply.update(id=r["id"], usage={}, result=body if body.startswith("{") else r["purpose"] + " " + body)
print(json.dumps(reply))
""")
    cli("runtime", "add", "local_reader", "--adapter", adapter, "--model", "test", "--reasoning", mode)
    cli("employee", "register", "interview_lead", "jebiga_business_analyst", "--runtime", "local_reader",
        "--basis", "Тестовый профиль", *(("--access", "flagship") if access else ()))


def admit_principal(test, cli, task, *, registered=False):
    q = ("qualify", task.name)
    role, name = "jebiga_business_analyst", "interview_lead"
    brief = ("brief", task.name, role)
    cli("result", task.name, stdin="Без профиля", fail=True)
    if not registered:
        register_principal(cli, task)
    prepared = json.loads(cli(*q, "prepare", "DISCOVERY"))
    test.assertTrue(prepared["new"])
    test.assertEqual(prepared["agent"], name)
    test.assertEqual(len(prepared["required"]), 14)
    test.assertEqual(set(prepared["required"].values()), {3})
    test.assertFalse(json.loads(cli(*q, "prepare", "DISCOVERY"))["new"])
    cli(*q, "candidate", "DISCOVERY", "other", role, "--basis", "Замена", fail=True)
    case = "Проведите интервью. Сравните два ответа."
    (task / "case.md").write_text(case)
    cli("staff", task.name, "issue", "DISCOVERY", name, "--issuer", "jebiga_staffing", "--case", "case.md")
    trial = json.loads(cli("run", task.name, "--work", "DISCOVERY", "--trial", name, stdin=case))
    grant = (*q, "admit", "DISCOVERY", name, "--reason", "Проверены все методики")
    (task / "check.md").write_text("Протокол демонстрационной проверки.")
    skills = list(prepared["required"])
    for skill in skills:
        if skill == skills[-1]:
            cli(*grant, fail=True)
        cli(*q, "record", "DISCOVERY", name, skill, "3", "pass", "--run-id", trial["id"],
            "--reviewer", "jebiga_staffing", "--proof", "check.md", "--observed", "Сопоставлены ответы")
    grant_record = json.loads(cli(*grant))
    test.assertEqual(grant_record["report"]["standing"], name)
    test.assertNotIn("recommended", grant_record["report"])
    cli(*brief, "--work", "DISCOVERY", fail=True)
    delivery = json.loads(cli(*q, "delivery", "DISCOVERY"))
    test.assertEqual((delivery["agent"], delivery["reasoning"]), (name, "max"))
    test.assertEqual(delivery["delivery"], "run")
    test.assertTrue(delivery["standing"])
    cli("result", task.name, stdin="Допуск не заменяет согласование", fail=True)


def run_ref(cli, task, data):
    receipt = cli("run", task.name, "--work", "DISCOVERY", stdin=json.dumps(data))
    return json.dumps({"run": json.loads(receipt)["id"]})


def message(cli, task, data, sender):
    receipt = cli("message", task.name, "send", "--from", sender, "--to", "jebiga_project_manager",
                  "--key", "proposal-" + uuid4().hex, stdin=json.dumps(data))
    return json.dumps({"message": json.loads(receipt)["id"]})
