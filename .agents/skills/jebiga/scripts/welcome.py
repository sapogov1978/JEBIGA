"""Обзор подключений для чата. Не запускает модели и не обновляет реестр."""

import shutil
import time

import connections
import host_context
import local_catalog
import offers
import resources
import runtime
from offers import zero_rate


def model_choice(language):
    """Вернуть один вопрос. Порядок подписей совпадает с порядком действий."""
    if language.partition("-")[0] == "ru":
        title = "Как вы хотите продолжить работу в JEBIGA?"
        labels = {"continue": "Продолжить с текущим набором моделей",
                  "connect": "Подключить и проверить другие модели"}
    else:
        title = "How would you like to proceed in JEBIGA?"
        labels = {"continue": "Continue with the current set of models",
                  "connect": "Connect and check other models"}
    return {"options": list(labels), "question": {"title": title, "options": list(labels.values())}}


def local_models(root, repo):
    """Проверить описание через штатный адаптер. Ограничить время ожидания всего списка."""
    models = {}
    deadline = time.monotonic() + 5
    try:
        source, _ = connections.resolve(repo, "ollama", None, None, root)
        status, names = local_catalog.probe(11434, ollama=True)
        if not names:
            return {}, status
    except resources.ERRORS:
        return {}, "adapter_error"
    complete = True
    for model in sorted(set(names)):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return models, "partial"
        try:
            description = runtime.describe(source, model, timeout=remaining)
            if description["adapter"] == "ollama" and description["delivery"] == "local":
                models[model] = description["engine"]
        except resources.ERRORS:
            complete = False
    return models, "listed" if complete else "partial"


def connected(root, catalog, profiles):
    """Читать только профили проекта. Публичная цена не подтверждает доступ по ключу."""
    data = resources.load(root)
    access = data.get("settings", {}).get("access", {})
    if data and resources.expired(data):
        return dict(registry="expired", services={name: dict(status="expired") for name in access})
    groups = {"zero_rate": set(), "other": set(), "unverified": set()}
    counts = {name: set() for name in access}
    for profile in profiles:
        if profile["blocked"] or profile["key"] == "missing":
            continue
        provider, model = profile["adapter"], profile["model"]
        entry = catalog.get(provider)
        if (not entry or profile.get("project_adapter") or entry["sha256"] != profile["sha256"]
                or not runtime.MODEL.fullmatch(model)):
            continue
        pair = (provider, model)
        original = data.get("profiles", {}).get(profile["name"])
        if not original or original != {k: v for k, v in profile.items() if k not in {"key", "blocked"}}:
            if profile["delivery"] == "external" and provider != "loopback":
                groups["unverified"].add(pair)
            continue
        if (provider not in access or provider in data["errors"]
                or any(profile.get(k) != v for k, v in access[provider].items())
                or (provider != "ollama" and (data["settings"]["offline"] or not profile["allow_external"]))
                or (entry.get("env") and (not profile.get("credential")
                                         or access[provider].get("credential") != profile["credential"]))):
            continue
        connections.validate(original, root)
        row = data["accounts"].get(provider, {}).get(model)
        if not row or row.get("model") != model or row.get("provider") != provider:
            continue
        until = resources.deadline(row)
        if until and until <= resources.clock():
            continue
        if provider == "codex" and not host_context.recent(row.get("cached_at"), 24):
            continue
        counts[provider].add(model)
        if not entry.get("env") or profile["delivery"] != "external":
            continue
        # Только OpenRouter возвращает цену вместе со списком моделей учётной записи.
        rate = row.get("tariff")
        free = provider == "openrouter" and zero_rate(rate) and rate.get("source") == resources.catalog.ROUTER
        groups["zero_rate" if free else "other"].add(pair)
    groups["unverified"] -= groups["zero_rate"] | groups["other"]
    services = {name: dict(status="connected" if models else "check", models=len(models))
                for name, models in counts.items()}
    return dict(services=services, registry="current" if data else "empty", checked_at=data.get("checked_at"),
                **{key: [dict(provider=p, model=m) for p, m in sorted(items)] for key, items in groups.items()})


def inventory(root):
    """Состояние служб по реестру без вызова адаптеров и чтения ключей."""
    catalog = connections.providers()
    chat = host_context.inspect(root)
    result = dict(host=chat["host"], current_chat=chat, services={}, zero_rate=[], other=[], unverified=[],
                  generation_tested=False)
    try:
        profiles = list(runtime.profiles(root))
        result.update(connected(root, catalog, profiles))
    except (*resources.ERRORS, RecursionError):
        profiles = []
        result["registry"] = "unavailable"
    cli = result["services"].setdefault("codex", dict(status="unverified"))
    cli["installed"] = bool(shutil.which(catalog["codex"]["cli"]))
    if not cli["installed"] and cli["status"] == "connected":
        cli["status"] = "check"
    return result, profiles


def overview(root, repo, *, full=False, language="en"):
    catalog = connections.providers()
    result, profiles = inventory(root)
    ollama, status = local_models(root, repo)
    result.update(local=sorted(ollama), local_complete=status in ("listed", "empty", "filtered"),
                  **model_choice(language))

    # Совпадение порта не доказывает, какое приложение обслуживает запросы.
    configured = {}
    for profile in profiles:
        provider = profile.get("adapter")
        if (profile.get("blocked", True) or provider not in ("ollama", "loopback")
                or profile.get("sha256") != catalog[provider]["sha256"]):
            continue
        try:
            connections.validate(profile, root)
        except resources.ERRORS:
            continue
        configured[(provider, profile.get("port"), profile["model"])] = profile["engine"]
    servers = local_catalog.scan(port for _, port, _ in configured)
    candidates, active = [], []
    for model, engine in ollama.items():
        match = configured.get(("ollama", None, model)) == engine
        (active if match else candidates).append(dict(provider="ollama", model=model, status="described"))
    checks = [dict(provider="ollama", status=status)]
    for server in servers:
        port = server["port"]
        checks.append(dict(port=port, status=server["status"]))
        for model in server["models"]:
            match = ("loopback", port, model) in configured
            (active if match else candidates).append(dict(provider="loopback", port=port, model=model, status="listed"))
    listed = {entry["model"] for entry in active + candidates}
    for item in local_catalog.files():
        if item["model"] not in listed:
            candidates.append(dict(item, status="files_only"))
    result["local_checks"] = checks
    result["local_candidates"] = candidates
    available = [dict(host=result["host"], status="current_chat"), *active]
    for key in ("zero_rate", "other"):
        for item in result[key]:
            available.append(dict(item, status="account_catalog", zero_rate=key == "zero_rate"))
    result["available"] = available
    exclude = {(item["provider"], item["model"]) for item in available if "provider" in item}
    result["offers"] = offers.read(root, full=full, exclude=exclude)
    # В чате не дублируем весь каталог крупного поставщика.
    for key in ("available", "local_candidates", "local", "zero_rate", "other", "unverified"):
        if not full and len(result[key]) > 12:
            result[key + "_total"] = len(result[key])
            result[key] = result[key][:12]
    return result
