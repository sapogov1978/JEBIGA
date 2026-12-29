"""Открытые предложения для текста. Не читает ключи, назначения и учётные записи."""

from datetime import datetime, timedelta
from decimal import Decimal
import re

import model_catalog as catalog
import model_knowledge as knowledge
import resources


def refresh(root):
    """Обновляет только открытые цены. Сохраняет последний успешный ответ при сбое."""
    fresh, failed = {}, []
    for source in catalog.PRICES:
        try:
            rows = catalog.public(source)
            fresh[source] = knowledge.entry(source, rows, resources.clock().isoformat())
        except resources.ERRORS:
            failed.append(source)
    knowledge.update(root, fresh)
    return failed


def amounts(rate):
    """Проверяет ставку за запрос и все виды текстовых токенов."""
    if not isinstance(rate, dict) or rate.keys() - {"source", "currency", "per_call", "per_million", "tiers"}:
        return None
    units, tiers = rate.get("per_million"), rate.get("tiers", {})
    if (rate.get("currency") != "USD" or not isinstance(units, dict) or not isinstance(tiers, dict)
            or units.keys() != {"input", "output", "cached", "write", "reasoning"}):
        return None
    values = [rate.get("per_call"), *units.values()]
    if not all(isinstance(v, str) and re.fullmatch(r"[0-9]{1,24}(?:\.[0-9]{1,24})?", v) for v in values):
        return None
    for threshold, tier in tiers.items():
        if (not re.fullmatch(r"[0-9]+", threshold) or not isinstance(tier, dict) or "tiers" in tier
                or tier.get("source") != rate.get("source")):
            return None
        extra = amounts(tier)
        if not extra:
            return None
        values.extend(extra)
    return values


def zero_rate(rate):
    values = amounts(rate)
    return bool(values) and all(Decimal(v) == 0 for v in values)


def offer(source, row, now):
    name, model = row["provider"], row["model"]
    item = dict(provider=name, model=model, source=source)
    if source == "openrouter":
        # Автоматический маршрут может заменить модель в ответе.
        if (name != source or model in ("openrouter/free", "openrouter/auto") or len(model) > 200
                or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*/[a-zA-Z0-9._:-]+", model)):
            return None
    elif not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,159}", model):
        return None
    until = resources.deadline(row)
    if until and until <= now:
        return None
    if source == "gemini_pricing":
        if name == "gemini" and row.get("free_tier") is True:
            return "free", dict(item, condition="free_tier_only")
        return None
    if source == "litellm" and (name not in catalog.VENDORS.values() or
            re.search(r"image|lyria|tts|embedding|transcrib|audio|live-|video|banana|imagine", model, re.I)):
        return None
    rate = row.get("tariff")
    if not amounts(rate) or rate.get("source") != catalog.PRICES[source]:
        return None
    if zero_rate(rate):
        # Ноль в сторонней таблице может означать отсутствие данных.
        if source == "openrouter":
            return "free", dict(item, condition="zero_text_rate")
        return None
    return "paid", dict(item, tariff=rate, condition="estimate" if source == "litellm" else "published")


def sample(rows, limit):
    """Включает в короткий список варианты от разных поставщиков."""
    first, rest = {}, []
    for item in rows:
        group = (item["provider"], item["model"].split("/")[0] if "/" in item["model"] else "")
        if group in first:
            rest.append(item)
        else:
            first[group] = item
    providers = {}
    for item in first.values():
        providers.setdefault(item["provider"], item)
    others = [item for item in first.values() if item not in providers.values()]
    return [*providers.values(), *others, *rest][:limit]


def read(root, *, full=False, provider=None, exclude=()):
    now = resources.clock()
    result = dict(reference_only=True, currency="USD", registration_required=True, sources={})
    groups = {"free": [], "paid": []}
    try:
        sources = knowledge.sources(root)
    except resources.ERRORS:
        sources = {}
    for source, url in catalog.PRICES.items():
        data = sources.get(source)
        try:
            stamp = datetime.fromisoformat(data["checked_at"])
            if stamp > now + timedelta(minutes=5) or not isinstance(data["rows"], list):
                raise ValueError
        except resources.ERRORS:
            result["sources"][source] = dict(status="unavailable", url=url)
            continue
        status = "stale" if now - stamp > timedelta(days=7) else "snapshot"
        result["sources"][source] = dict(status=status, url=url, checked_at=stamp.isoformat())
        for row in data["rows"]:
            try:
                candidate = offer(source, row, now)
                if not candidate:
                    continue
                kind, item = candidate
                if (not provider or provider == item["provider"]) and (item["provider"], item["model"]) not in exclude:
                    groups[kind].append(item)
            except resources.ERRORS:
                continue
    for kind, rows in groups.items():
        result[kind] = dict(count=len(rows), models=rows if full else sample(rows, 4))
    return result
