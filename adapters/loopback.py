"""Локальный адрес совместимого сервера. Сервер может передать данные дальше."""

from _api import chat_answer, chat_request
from http.client import HTTPConnection
import json
import sys

VERSION = "0.1.0"


def local_request(port, path, body=None):
    if type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError("Проверьте локальный порт.")
    conn = HTTPConnection("127.0.0.1", port, timeout=3 if body is None else 300)
    try:
        base = "/engines/v1" if port == 12434 else "/v1"
        data = None if body is None else json.dumps(body).encode()
        conn.request("GET" if data is None else "POST", base + path, data, {"Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("Служба не приняла запрос.")
        limit = 1_048_576 if body is None else 16_777_216
        raw = response.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("Слишком большой ответ.")
        return json.loads(raw)
    finally:
        conn.close()


def handle(request):
    port, model = request["port"], request["model"]
    if request["api"] != 1 or request.get("reasoning") or request["action"] not in {"describe", "run"}:
        raise ValueError("Проверьте запрос.")
    rows = local_request(port, "/models")["data"]
    item = next((row for row in rows if isinstance(row, dict) and row.get("id") == model), None)
    if (not item or "cloud" in model.lower() or item.get("type") == "embedding"
            or any(item.get(key) for key in ("remote", "remote_model", "remote_host"))
            or item.get("object", "model") != "model"):
        raise ValueError("Модель недоступна.")
    if request["action"] == "describe":
        return dict(api=1, model=model, adapter="loopback", version=VERSION,
                    engine=f"127.0.0.1:{port}", delivery="external", available=True, tools=[])
    result = local_request(port, "/chat/completions", chat_request(request))
    actual, answer, usage = chat_answer(result)
    if actual != model:
        raise ValueError("Сервер сменил модель.")
    return dict(api=1, model=model, id=request["id"], result=answer, usage=usage)


if __name__ == "__main__":
    print(json.dumps(handle(json.load(sys.stdin))))
