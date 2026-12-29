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
        if value in (str(n), action, label.casefold()):
            return action
    return None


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

    host = view["host"]
    chat = "Текущий чат" if ru else "Current chat"
    if host != "unknown":
        chat += " " + ("Codex" if host == "codex" else NAMES.get(host, host))
    available = [chat] + [item["model"] for item in view["available"][1:4]]
    more = view.get("available_total", len(view["available"])) - len(available)
    if more:
        available.append(f"ещё {more}" if ru else f"{more} more")
    if view["registry"] in ("unavailable", "expired"):
        available.append("реестр требует проверки" if ru else "check the connection registry")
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
    values = [", ".join(available), ", ".join(local), str(free["count"]), str(paid["count"])]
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
            full=False, has_task=False):
    """Выполнить один переход под блокировкой проекта. Ожидание ответа проходит вне блокировки."""
    file = checked(root / FILE)
    done = checked(root / "welcome.done")

    def save(steps):
        data = dict(schema=1, language=language, path=steps, question_id=uuid4().hex, in_task=has_task)
        runtime.save(file, data)
        return data

    state = load(file, language)
    ru = russian(language)
    closed = dict(language=language, show=False)
    if not again and not proceed:
        if not state and (done.exists() or has_task):
            return closed
        if (state and has_task and not state.get("in_task") and not state["path"]):
            return closed
    if again or not state:
        state = save([])
    path = state["path"]
    view = page(path, language)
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
        registry = resources.load(root)
        if resources.expired(registry):
            notice = ("Сведения о подключениях устарели. Обновите их перед добавлением службы." if ru else
                      "Update the existing connections before you add a service.")
            action = None
        elif action in registry.get("settings", {}).get("access", {}):
            notice = (f"{NAMES[action]} уже подключён. Выберите другую службу или вернитесь к обзору." if ru else
                      f"{NAMES[action]} is already connected. Select another service or go back.")
            action = None
    if action == "continue":
        runtime.save(done, 1)
        file.unlink()
        return closed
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
            notice = (f"{name} · моделей в каталоге — {count}. Пробных запусков не было." if ru else
                      f"{name} · {count} models in the catalog. No models were run.")
            state = save([])
    elif action:
        if action == "cancel":
            path = []
        elif action == "back":
            path = path[:-1]
        else:
            path = [*path, action]
        state = save(path)

    view = page(state["path"], language)
    if view["step"] == "overview":
        view.update(welcome.overview(root, repo, full=full, language=language))
    if result:
        view["connection"] = result
    text = question_text(view, language)
    if view["step"] == "overview":
        text = overview_text(view, ru) + "\n\n" + text
    if notice:
        text = notice + "\n\n" + text
    return dict(language=language, show=True, question_id=state["question_id"], text=text, **view)


def run(root, repo, args, language, lock, task_pattern):
    """Один вызов для чата или диалог без графического интерфейса."""
    answer, question_id = args.answer, args.question_id
    if (answer is None) != (question_id is None):
        raise ValueError("Передайте ответ и идентификатор показанного вопроса вместе.")
    while True:
        with lock(root, "project.lock"):
            tag = language()
            has_task = any(task_pattern.fullmatch(p.name) for p in checked(root / "tasks").glob("JEBIGA-*"))
            info = advance(root, repo, tag, answer=answer, question_id=question_id,
                           again=args.again, proceed=args.proceed, full=args.full, has_task=has_task)
            if args.interactive and not info["show"] and answer is None:
                info = advance(root, repo, tag, again=True, full=args.full)
        if not args.interactive and not args.text:
            return print(json.dumps(info, ensure_ascii=False))
        if not info["show"]:
            return print("Используем текущий набор моделей." if russian(tag) else "Using the current set of models.")
        print(info["text"])
        if not args.interactive:
            return
        try:
            answer = input("> ")
        except (EOFError, KeyboardInterrupt):
            return
        question_id = info["question_id"]
