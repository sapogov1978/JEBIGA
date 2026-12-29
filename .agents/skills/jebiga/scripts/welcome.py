"""Обзор подключений для чата. Не запускает модели и не обновляет реестр."""

import re
import time

import connections
import resources
import runtime


def zero_rate(rate):
    """Проверить все ставки нормализованного тарифа текстового запроса."""
    if not isinstance(rate, dict) or rate.keys() - {"source", "currency", "per_call", "per_million", "tiers"}:
        return False
    units, tiers = rate.get("per_million"), rate.get("tiers", {})
    if (rate.get("currency") != "USD" or not isinstance(units, dict) or not isinstance(tiers, dict)
            or units.keys() != {"input", "output", "cached", "write", "reasoning"}):
        return False
    amounts = [rate.get("per_call"), *units.values()]
    return (all(isinstance(v, str) and re.fullmatch(r"0(?:\.0+)?", v) for v in amounts)
            and all(zero_rate(tier) for tier in tiers.values()))


def local_models(root, repo):
    """Проверить описание через штатный адаптер. Ограничить время ожидания всего списка."""
    models = []
    deadline = time.monotonic() + 5
    try:
        source, _ = connections.resolve(repo, "ollama", None, None, root)
        names = connections.local_models()
        if names is None:
            return [], False
    except resources.ERRORS:
        return [], False
    complete = True
    for model in sorted(set(names)):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return models, False
        try:
            description = runtime.describe(source, model, timeout=remaining)
            if description["adapter"] == "ollama" and description["delivery"] == "local":
                models.append(model)
        except resources.ERRORS:
            complete = False
    return models, complete


def connected(root, catalog):
    """Читать только профили проекта. Публичная цена не подтверждает доступ по ключу."""
    data = resources.load(root)
    if data and resources.expired(data):
        return {"registry": "expired"}
    groups = {"zero_rate": set(), "other": set(), "unverified": set()}
    for profile in runtime.profiles(root):
        if profile["blocked"] or profile["key"] == "missing" or profile["delivery"] != "external":
            continue
        provider, model = profile["adapter"], profile["model"]
        entry = catalog.get(provider)
        if (not entry or profile.get("project_adapter") or entry["sha256"] != profile["sha256"]
                or not runtime.MODEL.fullmatch(model)):
            continue
        pair = (provider, model)
        original = data.get("profiles", {}).get(profile["name"])
        if (provider == "codex" or not original or
                original != {k: v for k, v in profile.items() if k not in {"key", "blocked"}}):
            groups["unverified"].add(pair)
            continue
        settings = data["settings"]
        if (settings["offline"] or provider not in settings["access"] or provider in data["errors"]
                or not profile["allow_external"] or not profile.get("credential")
                or settings["access"][provider].get("credential") != profile["credential"]):
            continue
        connections.validate(original, root)
        row = data["accounts"].get(provider, {}).get(model)
        if not row or row.get("model") != model or row.get("provider") != provider:
            continue
        until = resources.deadline(row)
        if until and until <= resources.clock():
            continue
        # Только OpenRouter возвращает цену вместе со списком моделей учётной записи.
        rate = row.get("tariff")
        free = provider == "openrouter" and zero_rate(rate) and rate.get("source") == resources.catalog.ROUTER
        groups["zero_rate" if free else "other"].add(pair)
    groups["unverified"] -= groups["zero_rate"] | groups["other"]
    return dict(registry="current" if data else "empty", checked_at=data.get("checked_at"),
                **{key: [dict(provider=p, model=m) for p, m in sorted(items)] for key, items in groups.items()})


def overview(root, repo):
    catalog = connections.providers()
    local, complete = local_models(root, repo)
    result = dict(host=connections.environment(catalog)["host"], local=local, local_complete=complete,
                  zero_rate=[], other=[], unverified=[], generation_tested=False, options=["continue", "connect"])
    try:
        result.update(connected(root, catalog))
    except resources.ERRORS:
        result["registry"] = "unavailable"
    return result
