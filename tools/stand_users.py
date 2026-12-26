"""Тестовые пользователи 1С для стенда разработки.

ВНИМАНИЕ. Скрипт МЕНЯЕТ список пользователей информационной базы.
Запускать только на тестовой базе и только с разрешения владельца.

    python tools/stand_users.py create <сервер> <база> <администратор>
    python tools/stand_users.py delete <сервер> <база> <администратор>
    python tools/stand_users.py grant  <сервер> <база> <администратор> <роль>
    python tools/stand_users.py staff  <сервер> <база> <администратор> <роль>
    python tools/stand_users.py bot    <сервер> <база> <администратор>

create:
    imcp_test    с паролем и ролью imcp_ИспользованиеСервиса (положительные тесты)
    imcp_norole  с паролем, без ролей (тест «нет прав: нет данных»)
  Пароли создаются случайными и записываются только в файл .env.stand в корне
  репозитория (в git не попадает). На экран пароли не выводятся.
delete:
    удаляет всех тестовых пользователей (откат).
grant:
    добавляет пользователю imcp_test роль конфигурации на чтение данных, пароль не меняется.
    На стенде: ТолькоПросмотр. Роли с правом «Администрирование» скрипт не выдаёт.
staff:
    вымышленный сотрудник с русским именем, ролью просмотра и входом по токену доступа (тесты бота).
bot:
    imcp_bot: служебный пользователь бота, видит только привязки Telegram.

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
BOT_ROLE = "imcp_СлужбаБота"
SETTINGS_ROLE = "СохранениеДанныхПользователя"  # роль БСП: только право сохранять свои настройки
TEST_USER = "imcp_test"
STAFF_USER = "Вымышлев Иван (imcp)"
BOT_USER = "imcp_bot"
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


def allow_token(conn, name: str) -> str:
    """Вход по токену доступа: так бот обращается к 1С с правами сотрудника."""
    user = call(conn.InfoBaseUsers, "FindByName", name)
    user.AccessTokenAuthentication = True
    call(user, "Write")
    return "разрешён вход по токену"


def delete(conn, name: str) -> str:
    user = call(conn.InfoBaseUsers, "FindByName", name)
    if user is None:
        return "не найден"
    call(user, "Delete")
    return "удалён"


def main() -> int:
    if len(sys.argv) != {"create": 5, "delete": 5, "grant": 6, "staff": 6, "bot": 5}.get(sys.argv[1] if len(sys.argv) > 1 else "", -1):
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
        elif action == "staff":
            # Сотрудник с русским именем для проверки бота: роль сервиса и роль просмотра из конфигурации.
            password = new_password()
            print(STAFF_USER, upsert(conn, STAFF_USER, password, [SERVICE_ROLE]))
            print(STAFF_USER, grant(conn, STAFF_USER, sys.argv[5]))
            print(STAFF_USER, allow_token(conn, STAFF_USER))
            print(TEST_USER, allow_token(conn, TEST_USER))
            save_env({"IMCP_IT_STAFF_USER": STAFF_USER, "IMCP_IT_STAFF_PASSWORD": password})
        elif action == "bot":
            password = new_password()
            print(BOT_USER, upsert(conn, BOT_USER, password, [SERVICE_ROLE, BOT_ROLE, SETTINGS_ROLE]))
            save_env({"IMCP_IT_BOT_USER": BOT_USER, "IMCP_IT_BOT_PASSWORD": password})
        elif action == "grant":
            print(TEST_USER, grant(conn, TEST_USER, sys.argv[5]))
        else:
            print(TEST_USER, delete(conn, TEST_USER))
            print(NOROLE_USER, delete(conn, NOROLE_USER))
            print(STAFF_USER, delete(conn, STAFF_USER))
            print(BOT_USER, delete(conn, BOT_USER))
            if ENV_FILE.exists():
                ENV_FILE.unlink()
                print(f"{ENV_FILE.name} удалён")
    finally:
        del conn, connector
        pythoncom.CoUninitialize()
    return 0


if __name__ == "__main__":
    sys.exit(main())
