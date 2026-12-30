"""Мастер подключений. В проект попадают только коды выбранных пунктов и номер вопроса."""

import json
import re
from types import SimpleNamespace
from uuid import uuid4

import connections
import local_catalog
import resources
import runtime
from teams import checked
import welcome


FILE = "welcome.json"
NAMES = {"openrouter": "OpenRouter", "gemini": "Google Gemini", "ollama": "Ollama",
         "loopback": "LM Studio / MLX / llama.cpp / vLLM / Docker Model Runner",
         "claude": "Claude", "deepseek": "DeepSeek", "grok": "Grok", "qwen": "Qwen", "codex": "Codex CLI"}


def russian(language):
    return language.partition("-")[0] == "ru"


def page(path, language):
    """Восстановить вопрос из пути. Номера в списке и действия формы имеют общий порядок."""
    ru = russian(language)
    if not path:
        return dict(step="overview", **welcome.model_choice(language))

    def menu(step, title, labels):
        labels["back"] = "Назад" if ru else "Back"
        if len(path) > 1:
            labels["cancel"] = "Отменить подключение" if ru else "Cancel setup"
        return dict(step=step, options=list(labels), question=dict(title=title, options=list(labels.values())))

    if len(path) == 1:
        catalog = connections.providers()
        choices = {k: v for k, v in NAMES.items() if k in catalog}
        return menu("provider", "Какую службу подключить?" if ru else "Which service do you want to connect?", choices)

    provider = path[1]
    name = NAMES[provider]
    entry = connections.providers()[provider]
    if "regions" in entry:
        regions = ({"singapore": "Сингапур", "beijing": "Пекин", "hong_kong": "Гонконг"} if ru else
                   {"singapore": "Singapore", "beijing": "Beijing", "hong_kong": "Hong Kong"})
        if len(path) == 2:
            return menu("region", f"Для какого региона выдан ключ {name}?" if ru else
                        f"Which region does your {name} key use?", {k: regions[k] for k in entry["regions"]})
        name += " · " + regions[path[2]]

    if provider == "loopback":
        if len(path) == 2:
            return menu("port", "На каком порту работает сервер на этом устройстве? Введите число от 1024 до 65535."
                        if ru else "Which port does the server on this device use? Enter a number from 1024 to 65535.", {})
        name = "127.0.0.1:" + path[2]

    if "env" in entry:
        methods = ({"configured": "Использовать ключ из настроек среды или рабочую запись",
                    "personal": "Использовать личный ключ из системного хранилища",
                    "new_personal": "Ввести и сохранить личный ключ в отдельном окне",
                    "new_work": "Ввести и сохранить рабочий ключ в отдельном окне",
                    "work": "Использовать рабочий ключ из системного хранилища",
                    "help": "Как получить ключ?"} if ru else
                   {"configured": "Use the key from the environment or the saved work key",
                    "personal": "Use the personal key from the system key store",
                    "new_personal": "Enter and save a personal key in a separate window",
                    "new_work": "Enter and save a work key in a separate window",
                    "work": "Use the work key from the system key store",
                    "help": "How do I get a key?"})
        if len(path) == 2 + int("regions" in entry):
            title = (f"Какой ключ использовать для {name}? Не отправляйте ключ в чат."
                     if ru else f"Which key do you want to use for {name}? Do not send the key in chat.")
            return menu("access", title, methods)
        if path[-1] == "help":
            title = (f"Откройте кабинет {name}. Выберите учётную запись и проект. Создайте ключ API. "
                     "Вернитесь к выбору ключа и укажите ввод в отдельном окне. Не вставляйте ключ в чат. Как продолжить?"
                     if ru else f"Sign in to {name}. Select your account and project. Create an API key. "
                     "Go back and select a separate window for key entry. Do not send the key in chat. What next?")
            return menu("help", title, {})
        title = (f"{name}. {methods[path[-1]]}. Разрешаете использовать этот ключ для запроса и обновления списка моделей?"
                 if ru else f"{name}. {methods[path[-1]]}. May JEBIGA use this key to get and update the model list?")
    elif provider == "loopback":
        title = (f"Разрешаете получать и обновлять список моделей с {name}? Сервер может пересылать данные."
                 if ru else f"May JEBIGA get and update the model list from {name}? This server can forward data.")
    elif provider == "codex":
        title = ("Разрешаете читать список моделей Codex CLI на устройстве и обновлять его в проекте?"
                 if ru else "May JEBIGA read the Codex CLI model list on this device and update the project catalog?")
    else:
        title = (f"Разрешаете запрашивать и обновлять список моделей {name} на этом устройстве?"
                 if ru else f"May JEBIGA get and update the {name} model list on this device?")
    title += (" Задания не передаются. Модели не запускаются." if ru else
              " JEBIGA will not send tasks or run models.")
    return menu("confirm", title, {"verify": "Разрешить и проверить" if ru else "Allow and check"})


def parse(view, answer):
    value = answer.strip().casefold()
    if view["step"] == "port" and re.fullmatch(r"[0-9]{4,5}", value) and local_catalog.valid_port(int(value)):
        return str(int(value))
    if value in ("отмена", "cancel") and view["step"] != "overview":
        return "cancel"
    for n, (action, label) in enumerate(zip(view["options"], view["question"]["options"], strict=True), 1):
        if view["step"] == "provider" and action in NAMES and value == NAMES[action].casefold():
            return action
        if value in (str(n), action, label.casefold()):
            return action
    return None


def model_count(count, ru):
    if not ru:
        return f"{count} model" + ("" if count == 1 else "s")
    last = count % 10 if count % 100 not in range(11, 15) else 0
    word = "модель" if last == 1 else "модели" if 2 <= last <= 4 else "моделей"
    return f"{count} {word}"


def chat_text(chat, ru):
    name = {"codex": "Codex", "claude": "Claude Code", "gemini": "Gemini CLI", "qwen": "Qwen Code",
            "unknown": "Текущий чат" if ru else "Current chat"}.get(chat["host"], chat["host"])
    lines = [f"🟢 {name} — " + ("текущая среда работы" if ru else "current workspace")]
    if chat["current_model"]:
        lines[0] += " · " + chat["current_model"]
    models = chat["models"]
    if models is not None:
        count = model_count(len(models), ru)
        if chat["model_source"] == "client":
            lines.append(f"Для агентов в чате — {count}." if ru else
                         f"The chat lists {count} for agents.")
        else:
            lines.append(f"В локальном каталоге {count}. Доступ в чате не проверен." if ru else
                         f"The local catalog lists {count}. Access in this chat is unknown.")
        if models:
            examples = list(models)[:2]
            if len(models) > len(examples):
                more = len(models) - len(examples)
                examples.append(f"ещё {more}" if ru else f"{more} more")
            lines[-1] += " " + ", ".join(examples) + "."
        if any(len(row.get("modes", [])) > 1 for row in models.values()):
            lines.append("Режим рассуждений можно выбрать для отдельных моделей." if ru else
                         "Some models have a choice of reasoning levels.")
    elif chat["model_source"] == "stale":
        lines.append("Список моделей устарел." if ru else "The model list is out of date.")
    agents = chat["independent_agents"]
    if agents is None:
        lines.append("Неизвестно, можно ли запускать отдельных агентов." if ru else
                     "Support for separate agents is unknown.")
    elif not agents:
        lines.append("Чат не поддерживает отдельных агентов." if ru else "This chat cannot start separate agents.")
    else:
        lines.append("Чат поддерживает отдельных агентов." if ru else "This chat supports separate agents.")
        if chat["agent_limit"] is not None:
            lines[-1] += (f' Лимит агентов — {chat["agent_limit"]}.' if ru else
                          f' Agent limit — {chat["agent_limit"]}.')
        if chat["delegation_requires_request"]:
            lines[-1] += " Для запуска нужна явная просьба." if ru else "You must request a launch."
        if chat["model_override_requires_request"]:
            lines[-1] += (" Смену модели нужно запросить отдельно." if ru else
                          "You must request a model change.")
        if chat["overrides_require_isolation"]:
            lines[-1] += (" Выбор модели или режима требует отдельного контекста." if ru else
                          "Model or reasoning overrides require a separate context.")
    return "\n".join(lines)


def service_label(provider, service, ru):
    name = NAMES[provider]
    status = service.get("status")
    if status == "connected":
        count = model_count(service["models"], ru)
        if provider == "codex":
            return (f"🟡 {name} — каталог подключён, {count}. Отдельный запуск не проверен" if ru else
                    f"🟡 {name} — catalog connected, {count}. Separate launch untested")
        return f"🟢 {name} — " + ("подключён, " if ru else "connected, ") + count
    if status == "expired":
        return f"🟡 {name} — " + ("сведения устарели" if ru else "out of date")
    if provider == "codex" and not service.get("installed"):
        return f"🟡 {name} — " + ("программа не найдена" if ru else "program not found")
    if status == "check":
        return f"🟡 {name} — " + ("проверьте подключение" if ru else "check the connection")
    if provider == "codex":
        return f"🟡 {name} — " + ("отдельный запуск требует проверки" if ru else "check separate launch")
    return name


def provider_view(view, root, ru):
    info, _ = welcome.inventory(root)
    for key in ("host", "current_chat", "services", "registry", "generation_tested"):
        view[key] = info[key]
    for n, action in enumerate(view["options"]):
        if action in info["services"]:
            view["question"]["options"][n] = service_label(action, info["services"][action], ru)


def overview_text(view, ru):
    """Краткий обзор для чата и терминала. Каталог не даёт права на вызов."""
    offers = view["offers"]
    sources = {"openrouter": "OpenRouter", "gemini_pricing": "Gemini", "litellm": "LiteLLM"}
    dates = []
    for key, row in offers["sources"].items():
        status = row["status"]
        date = row.get("checked_at", "")[:10]
        if status == "unavailable":
            date = "нет данных" if ru else "unavailable"
        elif status == "stale":
            date += " (устарело)" if ru else " (out of date)"
        dates.append(f"{sources[key]} {date}")

    available = [chat_text(view["current_chat"], ru)]
    for name, service in view["services"].items():
        if name in NAMES and service["status"] != "unverified":
            available.append(service_label(name, service, ru))
    for item in view["available"]:
        if item["status"] in ("described", "listed") and item["provider"] not in view["services"]:
            available.append(f'{NAMES[item["provider"]]} · {item["model"]}')
    if view["registry"] in ("unavailable", "expired"):
        available.append("Реестр требует проверки." if ru else "Check the connection registry.")
    local = []
    for item in view["local_candidates"][:3]:
        label = item["model"]
        if item["status"] == "files_only":
            label += " (только файл)" if ru else " (file only)"
        elif "port" in item:
            label += f' (127.0.0.1:{item["port"]})'
        local.append(label)
    more = view.get("local_candidates_total", len(view["local_candidates"])) - len(local)
    if more:
        local.append(f"ещё {more}" if ru else f"{more} more")
    if not local:
        local.append("В проверенных местах моделей для подключения не найдено." if ru else
                     "No other models found in the locations checked.")
    free, paid = offers["free"], offers["paid"]
    examples = ", ".join(i["model"] for i in free["models"][:2])
    # Для короткого примера берём только ставки без порогов и отдельной платы за вызов.
    price = ""
    for item in paid["models"]:
        rate = item["tariff"]
        if rate.get("tiers") or rate["per_call"] != "0":
            continue
        units = rate["per_million"]
        price = f'{item["model"]} · ${units["input"]} / ${units["output"]}'
        price += " за 1 млн входных / выходных токенов" if ru else " per million input / output tokens"
        if item["condition"] == "estimate":
            price += " (оценка)" if ru else " (estimate)"
        break
    titles = (["Сейчас", "На устройстве", "Бесплатные предложения", "Платные предложения"] if ru else
              ["Available", "On this device", "Free offers", "Paid offers"])
    values = ["\n".join(available), ", ".join(local), str(free["count"]), str(paid["count"])]
    if examples:
        values[2] += " · " + examples
    if price:
        values[3] += " · " + price
    lines = [f"{title} — {value}" for title, value in zip(titles, values)]
    lines.append(" · ".join(dates))
    lines.append("Бесплатный доступ зависит от тарифа и квоты. Для подключения к облаку нужен ключ."
                 if ru else "Free access depends on the plan and quota. You need a key for cloud access.")
    return "\n".join(lines)


def question_text(view, language):
    question = view["question"]
    lines = [question["title"]]
    lines.extend(f"{n}. {label}" for n, label in enumerate(question["options"], 1))
    if view["step"] != "port":
        lines.append("Ответьте номером варианта." if russian(language) else "Enter the number of your choice.")
    return "\n".join(lines)


def load(file, language):
    if not file.exists():
        return None
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
        if (not isinstance(data, dict) or data.get("schema") != 1 or data.get("language") != language
                or not isinstance(data.get("question_id"), str) or not re.fullmatch("[0-9a-f]{32}", data["question_id"])
                or not isinstance(data.get("path"), list) or len(data["path"]) > 4):
            return None
        # При повреждении записи не допускаем произвольный адрес, имя записи или действие.
        path = []
        for code in data["path"]:
            if (not isinstance(code, str) or code in ("back", "cancel", "verify", "continue")
                    or parse(page(path, language), code) != code):
                return None
            path.append(code)
        return data
    except (ValueError, KeyError, TypeError, RecursionError):
        return None


def verify(root, repo, path):
    provider = path[1]
    method = path[-1]
    args = SimpleNamespace(provider=provider, allow_external=provider != "ollama",
                           region=path[2] if provider == "qwen" else None,
                           port=int(path[2]) if provider == "loopback" else None,
                           account="personal" if method in ("personal", "new_personal") else "work",
                           new_key=method in ("new_personal", "new_work"))
    return resources.connect(root, repo, args, resources.load(root), stored=method in ("personal", "work"))


def advance(root, repo, language, *, answer=None, question_id=None, again=False, proceed=False,
            full=False, has_task=False, onboarding=None):
    """Выполнить один переход под блокировкой проекта. Ожидание ответа проходит вне блокировки."""
    file = checked(root / FILE)
    done = checked(root / "welcome.done")

    def save(steps):
        data = dict(schema=1, language=language, path=steps, question_id=uuid4().hex,
                    in_task=has_task, settings_only=settings_only)
        runtime.save(file, data)
        return data

    state = load(file, language)
    ru = russian(language)
    settings_only = again or bool(state and state.get("settings_only"))

    def closed():
        info = dict(language=language, show=False)
        if onboarding and not has_task and not settings_only:
            stage = onboarding(repo, language)
            if stage:
                info.update(intake=stage, text=stage["prompt"])
        return info

    if not again and not proceed:
        if not state and (done.exists() or has_task):
            return closed()
        if (state and has_task and not state.get("in_task") and not state["path"]):
            return closed()
    if again or not state:
        state = save([])
    path = state["path"]
    view = page(path, language)
    if view["step"] == "provider" and answer is not None and question_id == state["question_id"]:
        provider_view(view, root, ru)
    action = notice = result = None
    if answer is not None:
        if not question_id or question_id != state["question_id"]:
            notice = "Этот ответ относится к другому вопросу." if ru else "This answer is for a different question."
        else:
            action = parse(view, answer)
            if not action:
                notice = "Выберите один из указанных вариантов." if ru else "Select one of the available options."
    elif proceed:
        if path:
            raise ValueError("Завершите настройку или отмените подключение.")
        action = "continue"

    if view["step"] == "provider" and action in NAMES:
        if view["registry"] == "unavailable":
            action = None
        elif view["registry"] == "expired":
            notice = ("Сведения о подключениях устарели. Обновите их перед добавлением службы." if ru else
                      "Update the existing connections before you add a service.")
            action = None
        elif view["services"].get(action, {}).get("status") == "check":
            notice = (f"{NAMES[action]} уже настроен. Проверьте доступ к службе." if ru else
                      f"{NAMES[action]} is already configured. Check access to the service.")
            action = None
        elif view["services"].get(action, {}).get("status") == "connected":
            notice = (f"{NAMES[action]} уже подключён. Выберите другую службу или вернитесь к обзору." if ru else
                      f"{NAMES[action]} is already connected. Select another service or go back.")
            action = None
    if action == "continue":
        runtime.save(done, 1)
        file.unlink()
        return closed()
    if action == "verify":
        # Сначала погасить подтверждение. При сбое или повторе ответа не повторять запрос.
        state = save(path[:-1])
        try:
            result = verify(root, repo, path)
        except resources.ERRORS:
            notice = ("Подключение не добавлено. Проверьте доступ и настройки службы. Если ключ уже сохранён, выберите его."
                      if ru else "Could not add the connection. Check access and settings. If you saved the key, select it.")
        else:
            name, count = NAMES[result["provider"]], result["models"]
            notice = (f"{name} · служба вернула записей — {count}. Пробных запусков не было." if ru else
                      f"{name} returned {count} catalog entries. No models were run.")
            state = save([])
    elif action:
        if action == "cancel":
            path = []
        elif action == "back":
            path = path[:-1]
        else:
            path = [*path, action]
        state = save(path)

    if action:
        view = page(state["path"], language)
    if view["step"] == "overview":
        view.update(welcome.overview(root, repo, full=full, language=language))
    elif view["step"] == "provider" and "services" not in view:
        provider_view(view, root, ru)
    if result:
        view["connection"] = result
    text = question_text(view, language)
    if view["step"] == "overview":
        text = overview_text(view, ru) + "\n\n" + text
    elif view["step"] == "provider":
        note = ("Мастер учёл модели с действующими профилями. Пробных запусков не было." if ru else
                "Counts include models with active profiles. No test runs were made.")
        if view["registry"] == "unavailable":
            note = "Не удалось прочитать реестр подключений." if ru else "Cannot read the connection registry."
        text = chat_text(view["current_chat"], ru) + "\n" + note + "\n\n" + text
    if notice:
        text = notice + "\n\n" + text
    return dict(language=language, show=True, question_id=state["question_id"], text=text, **view)


def run(root, repo, args, language, lock, task_pattern, *, onboarding=None):
    """Один вызов для чата или диалог без графического интерфейса."""
    answer, question_id = args.answer, args.question_id
    if (answer is None) != (question_id is None):
        raise ValueError("Передайте ответ и идентификатор показанного вопроса вместе.")
    while True:
        with lock(root, "project.lock"):
            tag = language()
            has_task = any(task_pattern.fullmatch(p.name) for p in checked(root / "tasks").glob("JEBIGA-*"))
            info = advance(root, repo, tag, answer=answer, question_id=question_id,
                           again=args.again, proceed=args.proceed, full=args.full, has_task=has_task,
                           onboarding=onboarding)
            if args.interactive and not info["show"] and answer is None:
                info = advance(root, repo, tag, again=True, full=args.full, has_task=has_task)
        if not args.interactive and not args.text:
            return print(json.dumps(info, ensure_ascii=False))
        if not info["show"]:
            if "intake" in info:
                return print(info["text"])
            return print("Используем текущий набор моделей." if russian(tag) else "Using the current set of models.")
        print(info["text"])
        if not args.interactive:
            return
        try:
            answer = input("> ")
        except (EOFError, KeyboardInterrupt):
            return
        question_id = info["question_id"]
