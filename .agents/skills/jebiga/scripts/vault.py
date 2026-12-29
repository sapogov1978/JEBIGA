"""Запрос секрета на устройстве владельца. В профиле остаётся ссылка."""

import getpass
import re
import subprocess
import sys
import warnings


def backend():
    import keyring
    store = keyring.get_keyring()
    if type(store).__module__ not in ("keyring.backends.macOS", "keyring.backends.Windows",
                                     "keyring.backends.SecretService", "keyring.backends.kwallet"):
        raise ValueError("Нет системного хранилища.")
    return store


def read(provider, user):
    try:
        key = backend().get_password("JEBIGA." + provider, user)
        if key:
            return key
    except Exception:
        pass
    raise ValueError("Проверьте доступ к системному хранилищу.")


def window(provider, user):
    """Ввод вне чата. Не передавать значение в аргументах процесса и сообщениях об ошибках."""
    if not re.fullmatch(r"[a-z][a-z0-9_]*", provider):
        raise ValueError("Проверьте имя поставщика.")
    label = f"JEBIGA · {provider} · API key"
    if sys.platform == "darwin":
        result = subprocess.run(["/usr/bin/osascript", "-e",
                                 f'text returned of (display dialog "{label}" default answer "" with hidden answer)'],
                                stdin=subprocess.DEVNULL, capture_output=True)
        if result.returncode:
            raise ValueError("Окно ввода недоступно или ввод отменён.")
        value = result.stdout.decode("utf-8", errors="replace").removesuffix("\n")
    else:
        try:
            from tkinter import simpledialog
            value = simpledialog.askstring("JEBIGA", label, show="*")
        except Exception:
            raise ValueError("Окно ввода недоступно.") from None
    if not value:
        raise ValueError("Ввод отменён.")
    return store_key(provider, user, value)


def prompt(provider, user):
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise ValueError("Для ввода ключа нужен локальный терминал.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            value = getpass.getpass(f"{provider} · ключ API (Enter — пропустить) ")
        except (getpass.GetPassWarning, EOFError):
            raise ValueError("Нет защищённого ввода.") from None
    if not value:
        return None
    return store_key(provider, user, value)


def store_key(provider, user, value):
    service = "JEBIGA." + provider
    if not re.fullmatch(r"[!-~]+", value):
        raise ValueError("Проверьте формат ключа.")
    if sys.platform == "darwin":
        import ctypes
        security = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
        result = security.SecKeychainAddGenericPassword(None, len(service), service.encode(),
                                                      len(user), user.encode(), len(value), value.encode(), None)
        if result:
            raise ValueError("Запись не добавлена. Проверьте Связку ключей. Существующую запись программа сохраняет.")
        return "keychain:" + user
    try:
        store = backend()
        if not store.get_password(service, user):
            store.set_password(service, user, value)
            return "vault:" + user
    except Exception:
        pass
    raise ValueError("Проверьте системное хранилище keyring или задайте переменную окружения поставщика.")
