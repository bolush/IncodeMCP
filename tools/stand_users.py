"""Тестовые пользователи 1С для стенда разработки.

ВНИМАНИЕ. Скрипт МЕНЯЕТ список пользователей информационной базы.
Запускать только на тестовой базе и только с разрешения владельца.

    python tools/stand_users.py create <сервер> <база> <администратор>
    python tools/stand_users.py delete <сервер> <база> <администратор>
    python tools/stand_users.py grant  <сервер> <база> <администратор> <роль>

create:
    imcp_test    с паролем и ролью imcp_ИспользованиеСервиса (положительные тесты)
    imcp_norole  с паролем, без ролей (тест «нет прав: нет данных»)
  Пароли создаются случайными и записываются только в файл .env.stand в корне
  репозитория (в git не попадает). На экран пароли не выводятся.
delete:
    удаляет обоих пользователей (откат).
grant:
    добавляет пользователю imcp_test роль конфигурации на чтение данных, пароль не меняется.
    На стенде: ТолькоПросмотр. Роли с правом «Администрирование» скрипт не выдаёт.

Пароль администратора берётся из переменной окружения ONEC_PWD (по умолчанию пустой).
Данные базы (справочники, документы) скрипт не читает и не меняет.
"""
import os
import secrets
import sys
from pathlib import Path

import pythoncom
import win32com.client

SERVICE_ROLE = "imcp_ИспользованиеСервиса"
TEST_USER = "imcp_test"
NOROLE_USER = "imcp_norole"
ENV_FILE = Path(__file__).resolve().parents[1] / ".env.stand"


def call(obj, name, *args):
    obj._FlagAsMethod(name)
    return getattr(obj, name)(*args)


def new_password() -> str:
    return "Imcp-" + secrets.token_urlsafe(24) + "-9z"


def save_env(values: dict[str, str]) -> None:
    """Обновляет только указанные имена в .env.stand, остальные настройки стенда сохраняет."""
    current: dict[str, str] = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.startswith("#"):
                name, value = line.split("=", 1)
                current[name] = value
    current.update(values)
    ENV_FILE.write_text(
        "# Только для стенда разработки. В git не добавлять.\n" + "".join(f"{k}={v}\n" for k, v in current.items()),
        encoding="utf-8",
    )


def upsert(conn, name: str, password: str, roles: list[str]) -> str:
    users = conn.InfoBaseUsers
    user = call(users, "FindByName", name)
    action = "создан"
    if user is not None:
        # Удаляем целиком: так у тестового пользователя не останется лишних ролей.
        call(user, "Delete")
        action = "пересоздан"
    user = call(users, "CreateUser")
    user.Name = name
    user.FullName = "Incode MCP: тестовый пользователь стенда"
    user.StandardAuthentication = True
    user.OSAuthentication = False
    user.ShowInList = False
    user.Password = password
    for role_name in roles:
        role = call(conn.Metadata.Roles, "Find", role_name)
        if role is None:
            raise SystemExit(f"В базе нет роли {role_name}: сначала установите расширение IncodeMCP")
        call(user.Roles, "Add", role)
    call(user, "Write")
    return action


def grant(conn, name: str, role_name: str) -> str:
    user = call(conn.InfoBaseUsers, "FindByName", name)
    role = call(conn.Metadata.Roles, "Find", role_name)
    if user is None or role is None:
        raise SystemExit("Не найден пользователь или роль")
    if call(conn, "AccessRight", "Administration", conn.Metadata, role):
        raise SystemExit("Роль даёт право «Администрирование»: тестовому пользователю она не нужна")
    if call(user.Roles, "Contains", role):
        return f"роль {role_name} уже есть"
    call(user.Roles, "Add", role)
    call(user, "Write")
    return f"добавлена роль {role_name}"


def delete(conn, name: str) -> str:
    user = call(conn.InfoBaseUsers, "FindByName", name)
    if user is None:
        return "не найден"
    call(user, "Delete")
    return "удалён"


def main() -> int:
    if len(sys.argv) != {"create": 5, "delete": 5, "grant": 6}.get(sys.argv[1] if len(sys.argv) > 1 else "", -1):
        print(__doc__)
        return 2
    action, srv, ref, admin = sys.argv[1:5]
    sys.stdout.reconfigure(encoding="utf-8")

    pythoncom.CoInitialize()
    connector = win32com.client.Dispatch("V83.COMConnector")
    admin_password = os.environ.get("ONEC_PWD", "")
    conn = call(connector, "Connect", f'Srvr="{srv}";Ref="{ref}";Usr="{admin}";Pwd="{admin_password}";')
    try:
        if action == "create":
            test_password, norole_password = new_password(), new_password()
            print(TEST_USER, upsert(conn, TEST_USER, test_password, [SERVICE_ROLE]))
            print(NOROLE_USER, upsert(conn, NOROLE_USER, norole_password, []))
            save_env({
                "IMCP_IT_USER": TEST_USER, "IMCP_IT_PASSWORD": test_password,
                "IMCP_IT_NOROLE_USER": NOROLE_USER, "IMCP_IT_NOROLE_PASSWORD": norole_password,
                "IMCP_ONEC_USER": TEST_USER, "IMCP_ONEC_PASSWORD": test_password,
            })
            print(f"Пароли записаны в {ENV_FILE.name} (на экран не выводятся)")
        elif action == "grant":
            print(TEST_USER, grant(conn, TEST_USER, sys.argv[5]))
        else:
            print(TEST_USER, delete(conn, TEST_USER))
            print(NOROLE_USER, delete(conn, NOROLE_USER))
            if ENV_FILE.exists():
                ENV_FILE.unlink()
                print(f"{ENV_FILE.name} удалён")
    finally:
        del conn, connector
        pythoncom.CoUninitialize()
    return 0


if __name__ == "__main__":
    sys.exit(main())
