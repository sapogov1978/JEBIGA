"""Сведения о текущем чате. Они не разрешают подключение или запуск."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re

import connections
from teams import checked


FILE = "session-host.json"
MAX_REPORT = 65536
MODEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:/@+-]{0,199}")
MODE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,31}")
FLAGS = ("independent_agents", "delegation_requires_request", "model_override_requires_request",
         "overrides_require_isolation")
FIELDS = {"host", "models", "agent_limit", "current_model", *FLAGS}
INVALID = (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError)


def recent(stamp, hours):
    if not isinstance(stamp, str):
        return False
    try:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(stamp)
        return timedelta(0) <= age < timedelta(hours=hours)
    except INVALID:
        return False


def codex_catalog():
    """Из локального каталога нужны только имена, режимы и размеры контекста."""
    path = checked(Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "models_cache.json")
    if not path.is_file() or path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("Нет локального каталога Codex.")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data["models"], list):
        raise ValueError
    models = {}
    for row in data["models"]:
        name = row.get("slug")
        if (not isinstance(name, str) or not MODEL.fullmatch(name) or row.get("supported_in_api") is False
                or row.get("visibility", "list") not in ("list", "visible")):
            continue
        levels = row.get("supported_reasoning_levels", row.get("supported_efforts", []))
        if not isinstance(levels, list):
            levels = []
        efforts = [item.get("effort") if isinstance(item, dict) else item for item in levels]
        modes = list(dict.fromkeys(m for m in efforts if isinstance(m, str) and MODE.fullmatch(m)))
        default = row.get("default_reasoning_level")
        context = row.get("context_window")
        models[name] = dict(modes=modes, default=default if default in modes else None,
                            context=context if type(context) is int and context > 0 else None)
    stamp = data.get("fetched_at")
    return stamp if isinstance(stamp, str) else None, models


def session(host):
    """Сверять сеанс без записи его идентификатора."""
    key = os.environ.get("JEBIGA_SESSION_ID")
    if host == "codex":
        key = os.environ.get("CODEX_THREAD_ID") or os.environ.get("CODEX_SESSION_ID") or key
    if key:
        return sha256((host + "\0" + key).encode()).hexdigest()
    return None


def validate(report, environment):
    host = report["host"]
    if (not isinstance(host, str) or not re.fullmatch("[a-z][a-z0-9_-]{0,47}", host) or host == "unknown"
            or set(report) - FIELDS or (environment["hints"] and host not in environment["hints"])):
        raise ValueError
    for key in FLAGS:
        if key in report and type(report[key]) is not bool:
            raise ValueError
    limit = report.get("agent_limit")
    if limit is not None and (type(limit) is not int or not 0 <= limit <= 10000):
        raise ValueError
    if "current_model" in report and not MODEL.fullmatch(report["current_model"]):
        raise ValueError
    if report.get("independent_agents") is False and (limit or report.get("models")):
        raise ValueError
    for name, row in report.get("models", {}).items():
        if not MODEL.fullmatch(name) or not isinstance(row, dict) or set(row) - {"modes", "default", "context"}:
            raise ValueError
        modes = row.get("modes", [])
        if (not isinstance(modes, list) or any(not MODE.fullmatch(mode) for mode in modes)
                or "default" in row and row["default"] not in modes):
            raise ValueError
        if "context" in row and (type(row["context"]) is not int or row["context"] <= 0):
            raise ValueError
    return report


def observe(root, stream, save):
    """Принять только метаданные от клиента. Не сохранять исходный ввод или команды."""
    try:
        raw = stream.read(MAX_REPORT + 1)
        if len(raw) > MAX_REPORT:
            raise ValueError
        report = validate(json.loads(raw), connections.environment(connections.providers()))
        scope = session(report["host"])
        if not scope:
            raise ValueError
    except INVALID:
        raise ValueError("Проверьте формат сведений о чате и наличие идентификатора сеанса.") from None
    data = dict(scope=scope, at=datetime.now(timezone.utc).isoformat(), report=report)
    if len(json.dumps(data, indent=2)) > MAX_REPORT * 2:
        raise ValueError("Сократите отчёт о возможностях чата.")
    save(root / FILE, data)


def inspect(root, environment=None):
    """Предпочитать сведения клиента. Локальный каталог не подтверждает возможности чата."""
    env = environment or connections.environment(connections.providers())
    result = dict(host=env["host"], source="unknown", model_source="unknown", models=None, current_model=None,
                  agent_limit=None, generation_tested=False, **dict.fromkeys(FLAGS))
    try:
        path = checked(root / FILE)
        if path.is_file() and path.stat().st_size <= MAX_REPORT * 2:
            saved = json.loads(path.read_text(encoding="utf-8"))
            report = validate(saved["report"], env)
            scope = session(report["host"])
            if scope and saved["scope"] == scope and recent(saved["at"], 1):
                result.update(report, source="client")
                if "models" in report:
                    result["model_source"] = "client"
                    return result
    except (OSError, *INVALID):
        pass
    if result["host"] == "codex":
        try:
            stamp, models = codex_catalog()
            if recent(stamp, 24):
                result.update(model_source="cache", models=models)
            else:
                result.update(model_source="stale")
        except (OSError, *INVALID):
            pass
    return result
