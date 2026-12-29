"""Проверяет описания локальных моделей. Не запускает службы и не читает веса."""

from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection, HTTPException
from itertools import islice
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit


# Название приложения нельзя определить по номеру порта.
PORTS = (1234, 8000, 8080, 9931, 12434)
LIMIT = 1_048_576
MODEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:/@+-]{0,199}")


def valid_port(port):
    return type(port) is int and 1024 <= port <= 65535


def ports():
    found = set(PORTS)
    for item in os.environ.get("JEBIGA_LOCAL_PORTS", "").split(",")[:8]:
        if re.fullmatch(r"[0-9]{4,5}", item) and valid_port(int(item)):
            found.add(int(item))
    for key in ("OLLAMA_HOST", "OPENAI_BASE_URL"):
        address = os.environ.get(key, "")
        try:
            url = urlsplit(address if "://" in address else "http://" + address)
            if url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1") and valid_port(url.port):
                found.add(url.port)
        except ValueError:
            continue
    return sorted(found - {11434})


def eligible(item):
    model = item.get("id") if isinstance(item, dict) else None
    return (isinstance(model, str) and MODEL.fullmatch(model) and "cloud" not in model.lower()
            and not any(item.get(field) for field in ("remote_host", "remote_model", "remote"))
            and item.get("object", "model") == "model" and item.get("type") != "embedding")


def probe(port, *, ollama=False):
    """Запрашивает только каталог. Не следует перенаправлениям и не использует прокси."""
    if not valid_port(port):
        raise ValueError("Проверьте локальный порт.")
    base = "/engines/v1" if port == 12434 else "/v1"
    server = HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        server.request("GET", "/api/tags" if ollama else base + "/models")
        response = server.getresponse()
        if response.status in (401, 403):
            return "auth_required", []
        if response.status != 200:
            return "no_catalog", []
        body = response.read(LIMIT + 1)
        if len(body) > LIMIT:
            return "too_large", []
        rows = json.loads(body)["models" if ollama else "data"]
        if not isinstance(rows, list):
            return "invalid", []
        if ollama:
            rows = [dict(row, id=row.get("name")) for row in rows if isinstance(row, dict)]
        names = sorted({item["id"] for item in rows if eligible(item)})
        return ("listed" if names else "empty" if not rows else "filtered"), names
    except ConnectionRefusedError:
        return "refused", []
    except TimeoutError:
        return "timeout", []
    except (HTTPException, OSError, ValueError, TypeError, KeyError, RecursionError):
        return "invalid", []
    finally:
        server.close()


def files():
    """Проверяет типовые каталоги весов по именам файлов. Не обходит каталог проекта."""
    home = Path.home()
    hf = Path(os.environ.get("HF_HOME") or home / ".cache/huggingface")
    hub = Path(os.environ.get("HF_HUB_CACHE") or hf / "hub")
    ollama = Path(os.environ.get("OLLAMA_MODELS") or home / ".ollama/models")
    locations = [
        ("lm_studio", home / ".lmstudio/models", "*/*/*"),
        ("lm_studio", home / ".cache/lm-studio/models", "*/*/*"),
        ("huggingface", hub, "models--*/snapshots/*/*"),
        ("ollama", ollama / "manifests", "*/*/*/*"),
    ]
    seen = set()
    for origin, root, pattern in locations:
        if not root.is_absolute() or root.is_symlink():
            continue
        try:
            for path in islice(root.glob(pattern), 4096):
                if path.is_symlink() and origin != "huggingface":
                    continue
                if origin != "ollama" and path.suffix.lower() not in (".gguf", ".safetensors"):
                    continue
                if not path.is_file() or not path.stat().st_size:
                    continue
                parts = path.relative_to(root).parts
                if origin == "ollama":
                    model = ("" if parts[1] == "library" else parts[1] + "/") + parts[2] + ":" + parts[3]
                    if "cloud" in model.lower():
                        continue
                elif origin == "huggingface":
                    model = parts[0].removeprefix("models--").replace("--", "/")
                else:
                    model = "/".join(parts[:2])
                if MODEL.fullmatch(model):
                    seen.add((origin, model))
        except OSError:
            continue
    return [dict(origin=origin, model=model) for origin, model in sorted(seen)]


def scan(extra=()):
    targets = sorted(set(ports()) | {p for p in extra if valid_port(p)})
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(probe, targets))
    return [dict(port=p, status=status, models=names) for p, (status, names) in zip(targets, results)]
