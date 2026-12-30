from pathlib import Path
import json
import sqlite3
import subprocess
import sys
import unittest

import test_releases
from interview_fixture import register_principal

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "components/interview/tools"))
import interview


def question(key, *parents, owner="customer", areas=()):
    return dict(op="open", id=key, question=f"Как определить {key}?", decision=key,
                impact="Изменятся правила", risk="Ошибочное сравнение",
                owner=owner, when="сейчас", depends=list(parents), areas=list(areas))


def answer(key, text):
    return dict(op="answer", id=key, source="customer", answer=text, result=text)


def ask(key, branch=None):
    review = dict(focus=key.lower(), signal="ambiguity", authority="decision",
                  step="examples", applicable=True, blocked=False, applicability="Две трактовки одного правила",
                  gap="Граница правила", checked="Исходные условия и предыдущие ответы",
                  alternatives=[dict(answer="Да", effect="Включить случай"), dict(answer="Нет", effect="Исключить случай")],
                  neutral=True, plain=True)
    return dict(op="ask", id=key, review=review, **({"branch": branch} if branch else {}))


def wrap(key):
    return dict(op="wrap", id=key)


def feedback(key, text, more):
    return dict(op="answer", id=key, source="customer", answer=text, more=more)


def domain(*refs, key="D1", sufficient=True):
    return dict(op="domain", id=key, topic="Цель работы", depends=list(refs),
                need="Сверить условия с замыслом", sufficient=sufficient,
                kind="intent" if sufficient else "claim", statement="Нет исключений",
                basis="Подтверждено заказчиком" if sufficient else "Неизвестны исключения")


def draft(**updates):
    return dict(dict(title="Выдача заказов", problem="Покупатели ждут выдачи оплаченного заказа.",
                     impact="Некоторые уходят без заказа.", outcome="Получить заказ без повторного визита.",
                     scope="Только выдача в магазине.", details="## Проверка\n\nПолучить заказ за один визит.",
                     flow=["Заказ оплачен", "Очередь", "Повторный визит"]), **updates)


class TestInterview(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.state = interview.run(self.db)

    def commit(self, *changes, **extra):
        batch = {"version": self.state["version"], "method": self.state["method"], **extra}
        if changes:
            batch["changes"] = list(changes)
        self.state = interview.run(self.db, batch)
        return self.state

    def test_only_selected_profiles_affect_the_interview(self):
        self.assertEqual(self.state["profiles"], ["core"])
        self.assertEqual(self.state["guidance"], {})
        self.assertEqual(set(self.state["missing"]),
                         {"intent", "outcome", "scope", "authority", "success", "assumption"})
        core = self.state["method"]
        self.commit(dict(op="profile", name="process"), dict(op="profile", name="integration"),
                    question("transfer", areas=["handoff", "delivery"]))
        self.assertNotEqual(self.state["method"], core)
        self.assertEqual(set(self.state["guidance"]), {"process", "integration"})
        self.assertTrue({"handoff", "delivery"} <= self.state["missing"].keys())
        self.assertTrue({"control", "choice"}.isdisjoint(self.state["missing"]))
        self.assertEqual(interview.run(self.db), self.state)
        with self.assertRaises(ValueError):
            self.commit(question("wrong", areas=["control"]))

    def test_custom_area_is_local_and_participates_in_review(self):
        areas = list(self.state["missing"])
        self.commit(dict(op="area", name="speech", description="Что важно упомянуть в речи"),
                    question("goal", areas=areas), answer("goal", "Поблагодарить волонтёров"))
        saved = interview.run(self.db)
        self.assertEqual(saved["missing"], {"speech": "Что важно упомянуть в речи"})
        self.assertFalse(saved["ready_for_draft"])
        self.commit(question("thanks", areas=["speech"]), ask("thanks", "Благодарность"))
        self.commit(answer("thanks", "Помощь гостям фестиваля"), wrap("end"))
        self.commit(feedback("end", "Всё.", False), domain("goal", "thanks"))
        self.assertTrue(self.state["ready_for_draft"])
        other = sqlite3.connect(":memory:")
        self.addCleanup(other.close)
        self.assertNotIn("speech", interview.run(other)["missing"])

    def test_reject_invalid_profile_and_overlapping_areas_atomically(self):
        for name in ("../game", "task", "unknown"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.commit(dict(op="profile", name=name))
        area = dict(op="area", name="handoff", description="Кто отвечает за передачу")
        profile = dict(op="profile", name="process")
        for changes in ([dict(area, name="intent")], [area, area], [area, profile], [profile, area]):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.commit(*changes)
        self.assertEqual(interview.run(self.db)["version"], 0)

    def test_localized_wrap_keeps_the_question_and_decision(self):
        self.commit(dict(question("goal"), question="Quel est le but ?", decision="But"), ask("goal", "But"))
        self.commit(answer("goal", "Lire le texte"))
        batch = dict(version=self.state["version"], method=self.state["method"], changes=[wrap("end")])
        with self.assertRaisesRegex(ValueError, "question"):
            interview.run(self.db, batch, localized=True)
        closing = batch["changes"][0]
        closing["question"] = "Que souhaitez-vous ajouter ?"
        with self.assertRaisesRegex(ValueError, "decision"):
            interview.run(self.db, batch, localized=True)
        closing["decision"] = "Compléments"
        state = interview.run(self.db, batch, localized=True)
        self.assertEqual(state["nodes"]["end"]["question"], closing["question"])
        self.assertIn("Compléments (○)", interview.diagram(state, localized=True))
        self.assertIn("But (✓)", interview.diagram(state, localized=True))
        self.assertEqual(interview.run(self.db, history=True)[-1]["changes"], [closing])

    def test_wrap_once_per_topic_before_switch_or_review(self):
        areas = list(self.state["missing"])
        self.commit(question("a", areas=areas[:2]), ask("a", "Подача"))
        self.commit(answer("a", "Касание"), question("b", "a", areas=areas[2:]), ask("b", "Подача"))
        with self.assertRaises(ValueError):
            self.commit(wrap("early"))
        self.commit(answer("b", "Мяч улетает"))
        self.assertFalse(self.state["ready_for_draft"])
        with self.assertRaises(ValueError):
            self.commit(approval="Согласовано")
        with self.assertRaisesRegex(ValueError, "wrap"):
            self.commit(question("c"), ask("c", "Рейтинг"))
        self.commit(wrap("end"))
        saved = interview.run(self.db)
        self.assertEqual(saved["pending"], "end")
        self.assertEqual(saved["nodes"]["end"]["depends"], ["a", "b"])
        self.assertIn("Подача", saved["nodes"]["end"]["question"])
        with self.assertRaises(ValueError):
            self.commit(question("c"), ask("c", "Рейтинг"))
        for invalid in (answer("end", "нет"), feedback("end", " ", False),
                        feedback("end", "нет", "false"), dict(op="reopen", id="end")):
            with self.assertRaises(ValueError):
                self.commit(invalid)
        self.commit(feedback("end", "Нет, всё.", False), domain("a", "b"))
        self.assertTrue(self.state["ready_for_draft"])
        self.assertFalse(self.state["approved"])
        self.assertNotIn("result", self.state["nodes"]["end"])
        with self.assertRaises(ValueError):
            self.commit(wrap("again"))
        self.commit(question("c"), ask("c", "Рейтинг"))
        self.commit(answer("c", "Время"), wrap("end2"))
        self.assertEqual(self.state["nodes"]["end2"]["depends"], ["c"])

    def test_addition_keeps_topic_active_and_revisits_affected_answers(self):
        self.commit(question("input"), ask("input", "Управление"))
        self.commit(answer("input", "Касание"), question("rating", "input"),
                    answer("rating", "Один рейтинг"), wrap("extra"))
        reply = feedback("extra", "Ещё важна сила нажатия", True)
        with self.assertRaises(ValueError):
            self.commit(reply)
        self.assertEqual(interview.run(self.db)["pending"], "extra")
        with self.assertRaises(ValueError):
            self.commit(reply, question("force", "extra"), wrap("too_soon"))
        self.commit(reply, question("force", "extra"), ask("force", "Управление"))
        self.assertEqual(self.state["nodes"]["extra"]["answer"], reply["answer"])
        self.assertEqual(self.state["pending"], "force")
        self.commit(answer("force", "Меняет угол"), dict(op="link", id="rating", parent="force"))
        self.assertEqual(self.state["nodes"]["rating"]["status"], "open")
        self.assertEqual(self.state["branch"]["topic"], "Управление")
        self.commit(wrap("again"))
        self.assertEqual(self.state["nodes"]["again"]["depends"], ["input", "force"])
        self.commit(feedback("again", "Больше ничего", False))
        self.assertNotIn("branch", self.state)
        self.assertIn("rating", self.state["blockers"])
        self.assertEqual(self.state["rounds"], 4)

    def test_replay_and_continue_after_twelve_answers(self):
        # Сокращённые ответы первого интервью, отдельно от нового прогона.
        self.commit(dict(op="profile", name="game"))
        for i, text in enumerate([
            "Обновить старую аркаду", "Мяч уходит в трубу", "Отскакивает от стенок",
            "Продержаться дольше", "Рейтинг по времени", "Один промах завершает раунд",
            "Сравнить монетизацию", "Деформация от ударов", "Есть и изменение со временем",
            "Важна реакция", "Сила нажатия меняет угол", "Мастерство тоже даёт преимущество",
        ], 1):
            k = f"Q{i}"
            self.commit(question(k), ask(k))
            self.commit(answer(k, text))
        self.assertTrue(self.state["checkpoint"])
        self.assertFalse(self.state["ready_for_draft"])
        self.assertIn("authority", self.state["missing"])
        self.commit(question("rank", "Q5", "Q11", "Q12", areas=["comparison"]), ask("rank"))
        self.commit(answer("rank", "Обсудить раздельные рейтинги"))
        self.assertEqual(self.state["rounds"], 13)
        self.assertFalse(self.state["checkpoint"])
        self.assertEqual(len(self.state["nodes"]["rank"]["depends"]), 3)
        self.assertIn("n_Q11 --> n_rank", interview.diagram(self.state))

    def test_revision_affects_only_descendants(self):
        self.commit(question("input"), answer("input", "касание"),
                    question("skill", "input"), answer("skill", "реакция"),
                    question("rank", "skill"), answer("rank", "общий"),
                    question("goal"), answer("goal", "новая аркада"))
        self.commit(answer("input", "нажатие меняет угол"))
        nodes = self.state["nodes"]
        for key in ("skill", "rank"):
            self.assertEqual(nodes[key]["status"], "open")
        self.assertEqual(nodes["goal"]["status"], "closed")
        self.assertEqual(interview.run(self.db, history=True)[0]["changes"][1]["answer"], "касание")

    def test_no_second_question_and_no_asking_for_research(self):
        self.commit(question("goal"), question("market", owner="jebiga_marketing"), ask("goal"))
        for changes in [[ask("market")], [question("next"), ask("next")],
                        [dict(op="answer", id="goal", source="guess", answer="x", result="x")]]:
            with self.assertRaises(ValueError):
                self.commit(*changes)
        self.assertNotIn("next", interview.run(self.db)["nodes"])
        self.commit(answer("goal", "Для игры"))
        with self.assertRaises(ValueError):
            self.commit(ask("market"))
        self.commit(dict(op="delegate", id="market", owner="jebiga_marketing",
                         reason="Проверить спрос", when="до оценки"))
        self.assertIn("market", self.state["blockers"])
        self.assertEqual(self.state["rounds"], 1)

    def test_gap_blocks_draft_until_reassessment_or_review(self):
        self.commit(question("goal", areas=list(self.state["missing"])), answer("goal", "Построить космолёт"))
        self.assertEqual(self.state["unassessed"], ["goal"])
        self.assertFalse(self.state["ready_for_draft"])
        for invalid in (domain(), domain("absent"), dict(domain("goal"), sufficient="yes"),
                        dict(domain("goal"), basis=" ")):
            with self.assertRaises(ValueError):
                self.commit(invalid)
        self.commit(domain("goal", sufficient=False))
        self.assertEqual(self.state["domain_blockers"], {"D1": "staffing"})
        self.commit(dict(op="staffing", id="D1", route="unavailable", search="Каталог проекта",
                         reason="Нет подтверждённой компетенции", next="Запросить внешнюю проверку"))
        self.assertEqual(interview.run(self.db)["domain_blockers"], {"D1": "unavailable"})
        with self.assertRaises(ValueError):
            self.commit(draft=draft())
        with self.assertRaises(ValueError):
            self.commit(domain("goal"))
        with self.assertRaises(ValueError):
            self.commit(dict(op="expert", id="D1", finding="Готово", source="Отчёт"))
        self.commit(answer("goal", "Нужен рисунок для выставки"))
        self.assertEqual(self.state["domain_blockers"], {"D1": "stale"})
        self.commit(domain("goal"))
        self.assertTrue(self.state["ready_for_draft"])
        self.assertIn("n_goal -.-> d_D1", interview.diagram(self.state))

    def test_one_new_direction_does_not_cancel_independent_review(self):
        self.commit(question("A", areas=list(self.state["missing"])), answer("A", "Описать выдачу"),
                    question("B"), answer("B", "Один склад"), domain("A"), domain("B", key="D2"))
        self.assertTrue(self.state["ready_for_draft"])
        self.commit(question("C", "A"), answer("C", "Возврат без номера"))
        self.assertEqual(self.state["unassessed"], ["C"])
        self.commit(domain("C", key="D3", sufficient=False))
        for route in ("existing", "recruitment", "training", "qualification_update"):
            self.commit(dict(op="staffing", id="D3", route=route, search="Роли и методики проекта",
                             estimate="1 час", when="До подготовки документа",
                             reason="Нужна проверка", agent="ann", skill="reservation"))
            self.assertEqual(self.state["domain_blockers"], {"D3": "checking"})
            self.assertFalse(self.state["ready_for_draft"])
        self.commit(answer("A", "Описать выдачу по доверенности"))
        self.assertEqual(self.state["domain_blockers"], {"D1": "stale", "D3": "stale"})
        self.assertEqual(self.state["domains"]["D2"]["status"], "covered")
        self.assertIn("C", self.state["blockers"])

    def test_approval_is_bound_to_revision(self):
        with self.assertRaises(ValueError):
            self.commit(draft=draft())
        for area in list(self.state["missing"]):
            self.commit(question(area, areas=[area]), answer(area, "подтверждено"))
        self.commit(domain(*self.state["unassessed"]))
        self.assertTrue(self.state["ready_for_draft"])
        self.assertFalse(self.state["ready_for_review"])
        self.assertFalse(self.state["approved"])
        for invalid in (dict(approval="да"), dict(draft_version=1, approval="да"),
                        dict(draft=draft(), approval="да"), dict(draft=draft(problem=" "))):
            with self.assertRaises(ValueError):
                self.commit(**invalid)
        self.commit(draft=draft())
        self.assertTrue(self.state["ready_for_review"])
        with self.assertRaises(ValueError):
            self.commit(approval="да", draft_version=1, version=0)
        self.commit(approval="Согласовано", draft_version=1)
        self.assertTrue(self.state["approved"])
        self.assertFalse(self.state["ready_for_review"])
        self.commit(answer("intent", "Изменили цель"))
        self.assertFalse(self.state["ready_for_draft"])
        self.commit(domain(*self.state["unassessed"]))
        self.assertTrue(self.state["ready_for_draft"])
        self.assertFalse(self.state["approved"])
        with self.assertRaises(ValueError):
            self.commit(approval="Согласовано", draft_version=1)
        self.commit(question("new", "intent"))
        self.assertFalse(self.state["approved"])
        self.assertFalse(self.state["ready_for_draft"])

    def test_feedback_requires_new_document_and_explicit_approval(self):
        self.commit(question("goal", areas=list(self.state["missing"])), answer("goal", "Без очереди"), domain("goal"))
        self.commit(draft=draft())
        for number in (1, 2):
            self.commit(feedback=f"Замечание {number}", draft_version=number)
            self.assertFalse(interview.run(self.db)["ready_for_review"])
            with self.assertRaises(ValueError):
                self.commit(approval="Да", draft_version=number)
            if number == 1:
                with self.assertRaises(ValueError):
                    self.commit(draft=draft(revision_note="Ничего не изменилось"))
                self.commit(answer("goal", "За один визит"), domain("goal"))
                self.assertEqual(self.state["draft"]["feedback"], ["Замечание 1"])
            revised = draft(scope=f"Магазин {number}", revision_note="Уточнили место выдачи")
            self.commit(draft=revised)
            self.assertEqual(self.state["draft"]["number"], number + 1)
            self.assertFalse(self.state["approved"])
            for invalid in (dict(approval="Да", draft_version=number), dict(approval="Да"),
                            dict(approval="Да", feedback="Нет", draft_version=number + 1)):
                with self.assertRaises(ValueError):
                    self.commit(**invalid)
        self.commit(approval="Согласовано", draft_version=3)
        self.assertTrue(interview.run(self.db)["approved"])
        history = interview.run(self.db, history=True)
        self.assertEqual([h["feedback"] for h in history if "feedback" in h], ["Замечание 1", "Замечание 2"])
        self.commit(feedback="Нужно исправить", draft_version=3)
        self.assertFalse(self.state["approved"])

    def test_legacy_replies_survive_pause_without_fabricated_rounds(self):
        history = {"profiles": ["core"], "rounds": 0, "pending": None, "nodes": {}}
        for i in range(12):
            key = "Q" + str(i + 1)
            history["nodes"][key] = dict(question(key), status="closed", answer="Ответ", source="customer")
        row = (1, self.state["method"], "{}", json.dumps(history))
        self.db.execute("INSERT INTO revisions VALUES (?,?,?,?)", row)
        self.db.commit()
        state = interview.run(self.db, dict(version=1, note="Тема следующего вопроса"), action="pause")
        self.assertEqual((state["prior_answers"], state["customer_replies"], state["rounds"]), (12, 12, 0))
        self.assertTrue(state["checkpoint"])
        self.assertEqual(self.db.execute("SELECT * FROM revisions").fetchall(), [row])
        self.assertEqual(interview.run(self.db)["pause"], state["pause"])

    def test_current_chat_interviews_without_staff_models_or_grants(self):
        case = test_releases.TestReleases()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.run_cli(test_releases.ROOT / "install.py", "--core", "--module", case.module, ".")
        case.run_cli(case.cli, "install-roles", case.package)
        built = json.loads(case.run_cli(case.cli, "compose", "simple", "--from", case.components,
                                        "--goal", "Выяснить причину задержки", "--entry", test_releases.ANALYST,
                                        "--part", "interview"))
        self.assertEqual(built["participants"], [test_releases.ANALYST])
        self.assertNotIn("fact_checking", built["parts"])
        case.run_cli(case.cli, "new", "--team", "simple")
        task = case.first
        script = task / "team/tools/interview.py"

        def start():
            return json.loads(case.run_cli(script, "start", "--offline"))

        def send(state, *, fail=False, **data):
            batch = {"chat": dict(version=state["version"], method=state["method"], **data)}
            command = "resume" if "resume" in data else "record"
            reply = case.run_cli(script, command, stdin=json.dumps(batch), fail=fail)
            if not fail:
                return json.loads(reply)

        state = start()
        self.assertTrue(state["can_interview"])
        self.assertEqual(state["access"]["delivery"], "chat")
        self.assertEqual(state["access"]["role"], test_releases.ANALYST)
        self.assertEqual(len(state["access"]["methods"]), 14)
        self.assertNotIn("admission", state["access"])
        self.assertNotIn("assignment", state)
        self.assertNotIn("qualify", state["access"]["instructions"])
        opening = question("goal", areas=list(state["missing"]))
        send(state, changes=[opening, dict(op="ask", id="goal")], fail=True)
        send(state, changes=[opening, ask("goal")], author={"role": "jebiga_project_manager"}, fail=True)
        send(state, changes=[opening, ask("goal")], admission=1, fail=True)
        send(state, changes=[opening, ask("goal")])
        send(state, changes=[opening, ask("goal")], fail=True)
        self.assertEqual(case.run_cli(script, "prompt").strip(), opening["question"])
        state = start()
        self.assertEqual(state["nodes"]["goal"]["author"], {"delivery": "chat", "role": test_releases.ANALYST})
        self.assertNotIn("grant", state["nodes"]["goal"]["review_check"])
        case.run_cli(script, "pause", stdin=json.dumps(dict(version=1, note="Прервать интервью")))
        paused = start()
        self.assertFalse(paused["can_interview"])
        case.run_cli(script, "prompt", fail=True)
        send(paused, changes=[answer("goal", "Ответ")], fail=True)
        send(paused, resume="другая пауза", fail=True)
        state = send(paused, resume=paused["pause"]["id"])
        self.assertEqual(state["pending"], "goal")
        state = send(state, changes=[answer("goal", "Без очереди"), domain("goal"), wrap("more")])
        state = send(state, changes=[feedback("more", "Нет", False)])
        self.assertEqual(state["rounds"], 2)
        self.assertTrue(state["ready_for_draft"])
        state = send(state, draft=draft())
        self.assertTrue(state["ready_for_review"])
        case.run_cli(script, "handoff", fail=True)
        send(state, approval="Согласовано", draft_version=1, fail=True)
        case.run_cli(script, "record", stdin=json.dumps(dict(version=state["version"], method=state["method"],
                                                            approval="Согласовано", draft_version=1)))
        self.assertIn("Выдача заказов", case.run_cli(script, "handoff"))
        self.assertFalse(start()["can_interview"])
        view = case.run_cli(case.cli, "context", task.name)
        self.assertIn("Основной чат — " + test_releases.ANALYST, view)
        self.assertIn("Получен согласованный отчёт — problem-v1.md", view)
        for path in (task / "staffing.json", task / "qualifications.json", task / "runs",
                     task.parents[1] / "employees.json"):
            self.assertFalse(path.exists(), path)

    def test_changed_answer_restores_only_affected_methods(self):
        graph = dict(nodes={}, profiles=["core"], rounds=0, pending=None)
        rules = interview.method(graph)[0]

        def apply(*items):
            interview.apply(graph, dict(author={"delivery": "chat"}, changes=list(items)), rules)

        apply(question("cost"), answer("cost", "Нет расходов"), question("time"), answer("time", "Срок свободный"))
        apply(dict(op="exclude_method", technique="five_whys", reason="Нет события", depends=["cost"]),
              dict(op="exclude_method", technique="event_storming", reason="Нет процесса", depends=["time"]))
        apply(answer("cost", "Есть расходы"))
        self.assertEqual(set(graph["inactive_methods"]), {"event_storming"})
        apply(dict(op="restore_method", technique="event_storming", reason="Появились этапы"))
        self.assertFalse(graph["inactive_methods"])

    def test_wizard_opens_analyst_and_postpones_other_assignments(self):
        from zipfile import ZipFile
        case = test_releases.TestReleases()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.run_cli(case.build, "--chat", "--output", case.out)
        with ZipFile(next(case.out.glob("jebiga-chat-*.zip"))) as archive:
            archive.extractall(case.home)
        case.project = case.home / "JEBIGA"
        case.cli = case.project / test_releases.SKILL / "scripts/jebiga.py"
        root = case.project / ".jebiga"
        task = case.first = root / "tasks/JEBIGA-001"
        tool = task / "team/tools/interview.py"

        def cli(*args, **kw):
            return case.run_cli(case.cli, *args, **kw)

        def wizard(*args):
            return json.loads(cli("runtime", "welcome", *args))

        def finish(menu):
            return wizard("--question-id", menu["question_id"], "--answer", "1")

        def start():
            return json.loads(case.run_cli(tool, "start", "--offline"))

        def record(*changes, fail=False, **data):
            state = start()
            payload = dict(version=state["version"], method=state["method"])
            if changes:
                data = {"changes": list(changes)}
            payload.update(data)
            if "draft_version" not in data:
                payload = dict(chat=payload)
            reply = case.run_cli(tool, "record", stdin=json.dumps(payload), fail=fail)
            if not fail:
                return json.loads(reply)

        cli("language", "ru")
        menu = wizard()
        self.assertNotIn("intake", menu)
        self.assertNotIn("intake", finish(dict(menu, question_id="expired")))
        ready = finish(menu)
        self.assertFalse(ready["show"])
        self.assertEqual(ready["text"], "Что вы хотите сделать?")
        self.assertNotIn("options", ready)
        intake = ready["intake"]
        self.assertEqual(intake["role"], test_releases.ANALYST)
        self.assertEqual(intake["delivery"], "chat")
        self.assertEqual(intake["effort_policy"], "maximum_available")
        self.assertEqual(len(intake["methods"]), 14)
        self.assertEqual(wizard()["intake"], intake)
        self.assertNotIn("intake", finish(wizard("--again")))
        self.assertFalse(task.exists())
        created = cli("new")
        self.assertIn("Основной чат — " + test_releases.ANALYST, created)
        self.assertNotIn("jebiga_project_manager", created)
        self.assertNotIn("intake", wizard())
        self.assertIn("Основной чат — " + test_releases.ANALYST, cli("context", task.name))
        self.assertNotIn("intake", finish(wizard("--again")))
        state = start()
        self.assertTrue(state["access"]["chat_only"])
        self.assertEqual(state["access"]["methods"], intake["methods"])
        for cmd in [("staff", task.name, "status"), ("qualify", task.name, "prepare", "DISCOVERY")]:
            self.assertIn("согласуйте", cli(*cmd, fail=True))
        self.assertFalse(json.loads(case.run_cli(tool, "start", "--external", "--offline"))["can_interview"])
        case.run_cli(tool, "staffing", fail=True)
        drop = dict(op="exclude_method", technique="five_whys", reason="Событие ещё не происходило", depends=["goal"])
        record(drop, fail=True)
        opening = question("goal", areas=list(state["missing"]))
        record(opening, ask("goal"))
        record(answer("goal", "Открываем новый пункт"), domain("goal"), drop)
        record(dict(drop, technique="fact_checking"), fail=True)
        self.assertEqual(len(start()["access"]["methods"]), 13)
        self.assertNotIn("five_whys", json.loads(case.run_cli(tool, "techniques")))
        self.assertEqual(json.loads(case.run_cli(tool, "techniques", "--signal", "cause")), {})
        self.assertNotIn("Экспертиза five_whys", cli("context", task.name))
        self.assertIn("five_whys", start()["inactive_methods"])
        record(question("delay", "goal"), ask("delay", "goal"))
        record(dict(answer("delay", "В другом пункте были очереди"), signals=["cause"]),
               domain("delay", key="D2", sufficient=False), wrap("more"))
        self.assertEqual(len(start()["access"]["methods"]), 14)
        self.assertIn("Экспертиза five_whys", cli("context", task.name))
        state = record(feedback("more", "Нет", False))
        self.assertTrue(state["ready_for_draft"])
        self.assertEqual(state["domains"]["D2"]["status"], "pending_review")
        record(draft=draft())
        self.assertIn("Требует проверки", (task / "problem-v1.md").read_text())
        for path in ("qualifications.json", "staffing.json", "runs"):
            self.assertFalse((task / path).exists())
        self.assertFalse((root / "employees.json").exists())
        record(draft_version=1, approval="Согласовано")
        self.assertIn("Основной чат — jebiga_project_manager", cli("context", task.name))
        cli("staff", task.name, "status")

    def test_manager_receives_only_current_approved_report(self):
        case = test_releases.TestReleases()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.staffed_project("report", "Выяснить причины очередей", parts=("management_methods", "interview"))
        task = case.first
        script = task / "team/tools/interview.py"
        manager = "jebiga_project_manager"
        route = case.home / "route.json"
        route.write_text(json.dumps(dict(risk="low", complexity="simple", reversible=True, uncertainty="clear",
                                         obligations=[], reason="Сверить названия с исходным перечнем")))

        def invoke(action, *args, **kw):
            return case.run_cli(case.cli, action, task.name, *args, **kw)

        def record(**payload):
            state = json.loads(case.run_cli(script, "show"))
            payload.update(version=state["version"], method=state["method"])
            if "changes" in payload or "draft" in payload:
                payload = dict(chat=payload)
            return json.loads(case.run_cli(script, "record", stdin=json.dumps(payload)))

        def analyst_only():
            view = invoke("context")
            self.assertIn("Основной чат — " + test_releases.ANALYST, view)
            self.assertIn("requirements_interview", view)
            self.assertNotIn("До подбора разложите цель", view)
            self.assertNotIn("Управление —", view)
            self.assertNotIn("Получен согласованный отчёт", view)
            invoke("brief", manager, fail=True)
            invoke("manage", "route", route, fail=True)

        analyst_only()
        invoke("equip", manager, "requirements_interview", fail=True)
        request = case.intake("goal", "Получить заказ")
        record(changes=[question("goal", areas=list(self.state["missing"])), request, domain("goal")])
        record(draft=draft())
        analyst_only()
        record(draft_version=1, feedback="Уточните состав заказов")
        record(draft=draft(scope="Оплаченные заказы", revision_note="Уточнили состав заказов"))
        analyst_only()
        record(draft_version=2, approval="Согласую вторую редакцию")
        view = invoke("context")
        self.assertIn("Основной чат — " + manager, view)
        self.assertIn("Получен согласованный отчёт — problem-v2.md · редакция 2", view)
        self.assertIn("До подбора разложите цель", view)
        self.assertNotIn("Ведите интервью в текущем чате", view)
        self.assertIn("Оплаченные заказы", case.run_cli(script, "handoff"))
        self.assertEqual(json.loads(invoke("manage", "route", route))["mode"], "single")
        path = task / "problem-v2.md"
        original = path.read_bytes()
        path.write_text("Другая редакция")
        analyst_only()
        path.write_bytes(original)
        self.assertIn("Основной чат — " + manager, invoke("context"))
        record(draft_version=2, feedback="Пересмотрим границы")
        analyst_only()

    def test_standing_assignment_never_substitutes_a_cheaper_or_manual_analyst(self):
        case = test_releases.TestReleases()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.staffed_project("service", "Выяснить причину задержки", parts=("interview",))
        script = case.first / "team/tools/interview.py"

        def cli(*args, **kwargs):
            return case.run_cli(case.cli, *args, **kwargs)

        def start():
            state = json.loads(case.run_cli(script, "start", "--external", "--offline"))
            self.assertFalse(state["can_interview"])
            self.assertEqual(state["version"], 0)
            return state

        local = json.loads(case.run_cli(script, "start", "--offline"))
        self.assertTrue(local["can_interview"])
        self.assertEqual(local["access"]["delivery"], "chat")
        self.assertIn("interview_lead", start()["access"]["reason"])
        case.employee("other", test_releases.ANALYST)
        case.propose("recruitment", test_releases.ANALYST, "--employee", "other", fail=True)
        register_principal(cli, case.first, mode="low", access=False)
        self.assertIn("класса", start()["access"]["reason"])
        revise = ("employee", "revise", "interview_lead", "--access", "flagship", "--basis", "Проверка")
        cli(*revise, "--runtime", "local_reader")
        self.assertIn("максимальный", start()["access"]["reason"])
        cli(*revise, "--manual")
        self.assertIn("профиль среды", start()["access"]["reason"])
        cli("runtime", "add", "top", "--adapter", case.first / "reader.py", "--model", "test", "--reasoning", "max")
        cli(*revise, "--runtime", "top")
        self.assertTrue(start()["assignment"]["new"])
        self.assertFalse(start()["assignment"]["new"])
        blocked = case.staff("match", "DISCOVERY", "--issuer", "jebiga_staffing", fail=True)
        self.assertIn("qualify prepare", blocked)
        self.assertFalse((case.first / "runs").exists())
        history = json.loads(cli("qualify", case.first.name, "history", "DISCOVERY"))
        self.assertEqual([row["action"] for row in history], ["define", "candidate"])
        folder = case.first / "team/methods/qualification"
        weak = case.first / "weak.toml"
        weak.write_text((folder / "discovery.toml").read_text().replace("discovery = 3", "discovery = 2"))
        cli("qualify", case.first.name, "define", weak, "--catalog", folder / "competencies.toml", fail=True)
        case.propose("release", test_releases.ANALYST, "--employee", "interview_lead", fail=True)

    def test_installed_interview_only_accepts_results_of_current_work(self):
        case = test_releases.TestReleases()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.staffed_project("pickup", "Сверить условия выдачи", test_releases.ANALYST, parts=("interview",))
        script = case.first / "team/tools/interview.py"
        initial = json.loads(case.run_cli(script, "start", "--external", "--offline"))
        base = dict(version=0, method=initial["method"])
        bypass = dict(base, changes=[question("goal"), answer("goal", "Выдача заказа")])
        for data in (bypass, dict(base, draft=draft()), dict(base, changes=[wrap("W")]), {"run": "0" * 32}):
            case.run_cli(script, "record", stdin=json.dumps(data), fail=True)
        case.admit_analyst()
        case.run_cli(script, "record", stdin=case.analyst_run(**bypass), fail=True)
        self.assertEqual(json.loads(case.run_cli(script))["version"], 0)
        receipt = case.analyst_run(**base, changes=[question("goal"), ask("goal")])
        runs = [json.loads(path.read_text()) for path in (case.first / "runs").glob("*.json")]
        trial = next(row["id"] for row in runs if row["binding"]["purpose"] == "trial")
        case.run_cli(script, "record", stdin=json.dumps(dict(run=trial)), fail=True)
        case.run_cli(script, "record", stdin=json.dumps(dict(message=1)), fail=True)
        case.run_cli(script, "record", stdin=receipt)
        case.run_cli(script, "record", stdin=receipt, fail=True)
        self.assertEqual(case.run_cli(script, "prompt").strip(), question("goal")["question"])
        path = case.first / "runs" / (json.loads(receipt)["run"] + ".json")
        original = path.read_bytes()
        path.unlink()
        case.run_cli(script, "prompt", fail=True)
        path.write_bytes(original)
        case.run_cli(script, "pause", stdin=json.dumps(dict(version=1, note="Уже заданный вопрос")))
        state = json.loads(case.run_cli(script))
        case.run_cli(script, "prompt", fail=True)
        case.record_interview(changes=[answer("goal", "Да")], fail=True)
        resume = case.analyst_run(version=1, method=state["method"], resume=state["pause"]["id"])
        case.run_cli(script, "resume", stdin=resume)
        self.assertEqual(case.run_cli(script, "prompt").strip(), question("goal")["question"])
        state = case.record_interview(changes=[answer("goal", "Да"), wrap("extra")])
        self.assertEqual((state["prior_answers"], state["customer_replies"], state["rounds"]), (0, 1, 1))
        self.assertEqual(state["nodes"]["extra"]["author"]["agent"], "interview_lead")
        stale = case.analyst_run(version=state["version"], method=state["method"],
                                 changes=[feedback("extra", "Нет", False)])
        (case.first / "check.md").write_text("Изменённый протокол испытания.")
        case.run_cli(script, "prompt", fail=True)
        case.run_cli(script, "record", stdin=stale, fail=True)
        self.assertEqual(json.loads(case.run_cli(script))["pending"], "extra")

    def test_handoff_requires_exact_approved_file_in_task(self):
        case = test_releases.TestReleases()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.staffed_project("handoff", "Согласовать выдачу заказа", test_releases.ANALYST, parts=("interview",))
        case.admit_analyst()
        task = case.first
        script = task / "team/tools/interview.py"

        def cli(action, *, fail=False, **data):
            if data:
                state = json.loads(cli("show"))
                data.update(version=state["version"], method=state["method"])
            body = case.analyst_run(**data) if "changes" in data or "draft" in data else json.dumps(data)
            run = subprocess.run([sys.executable, script, action], input=body,
                                 text=True, capture_output=True)
            self.assertEqual(run.returncode, int(fail), run.stderr)
            self.assertNotIn("Traceback", run.stderr)
            return run.stdout

        areas = list(self.state["missing"])
        intake = case.intake("goal", "Получить заказ")
        opening = question("goal", areas=areas)
        cli("record", changes=[opening, dict(intake, answer="Другая цитата")], fail=True)
        state = json.loads(cli("record", changes=[opening, intake, domain("goal")]))
        self.assertEqual((state["customer_replies"], state["rounds"]), (0, 0))
        cli("handoff", fail=True)
        path = task / "problem-v1.md"
        path.symlink_to(task / "revision")
        cli("record", draft=draft(), fail=True)
        path.unlink()
        cli("record", draft=draft())
        original = path.read_text()
        self.assertIn("flowchart TD", original)
        cli("handoff", fail=True)
        cli("record", draft_version=1, feedback="Исправьте границы")
        cli("record", draft=draft(scope="Выдача в пункте", revision_note="Изменили место выдачи"))
        self.assertEqual(path.read_text(), original)
        latest = task / "problem-v2.md"
        text = latest.read_text()
        latest.write_text("Другой документ")
        cli("record", draft_version=2, approval="Согласовано", fail=True)
        latest.write_text(text)
        cli("record", draft_version=2, approval="Согласовано")
        self.assertEqual(cli("handoff"), text)
        latest.unlink()
        self.assertTrue(json.loads(cli("show"))["document_changed"])
        cli("handoff", fail=True)
        latest.write_text(text)
        guide = task / "team/methods/interview/interview.md"
        guide.write_text(guide.read_text() + "\nНовая методика\n")
        cli("handoff", fail=True)
        guide.write_text(guide.read_text().removesuffix("\nНовая методика\n"))
        self.assertEqual(cli("handoff"), text)
        case.run_cli(case.cli, "memory", task.name, "put", "goal", "--base", "1", "--author", "customer",
                     "--kind", "intake", "--source", "Уточнение", stdin="Отменить заказ")
        cli("handoff", fail=True)

    def test_bad_branch_rejected_atomically(self):
        malformed = question("Q")
        del malformed["risk"]
        for op in (malformed, question("orphan", "absent"), question("x", areas=["bad"])):
            with self.assertRaises(ValueError):
                self.commit(op)
        self.assertEqual(interview.run(self.db)["version"], 0)

    def test_repeated_question_under_new_id(self):
        self.commit(question("first"), answer("first", "Ответ уже известен."))
        duplicate = question("another")
        duplicate["question"] = "Как   определить FIRST ?"
        with self.assertRaisesRegex(ValueError, "first"):
            self.commit(duplicate, ask("another"))
        self.assertIsNone(interview.run(self.db)["pending"])

    def test_objection_does_not_confirm_a_requirement(self):
        for i in range(11):
            key = f"Q{i}"
            self.commit(question(key), ask(key))
            self.commit(answer(key, f"ответ {i}"))
        self.commit(question("stage", areas=["scope"]), ask("stage"))
        self.commit(dict(op="withdraw", id="stage", feedback="Что такое первый этап?",
                         reason="Предложение готовит команда", when="до согласования",
                         owner="jebiga_product_manager"))
        self.assertEqual((self.state["turns"], self.state["rounds"]), (12, 11))
        self.assertTrue(self.state["checkpoint"])
        self.assertIn("scope", self.state["missing"])
        self.assertNotIn("result", self.state["nodes"]["stage"])
        self.assertIsNone(self.state["pending"])
        self.commit(question("next"), ask("next"))
        self.assertEqual(self.state["pending"], "next")


if __name__ == "__main__":
    unittest.main()
