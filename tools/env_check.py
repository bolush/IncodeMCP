"""Проверка окружения: что за конфигурация в базе 1С и какие права у пользователя.

Только чтение метаданных через COM-соединение (V83.COMConnector).
Данные базы (справочники, документы, регистры) не читаются и не меняются.
Персональные данные не выводятся: из сведений о пользователе берётся только
имя входа, признак пароля и список ролей.

Запуск (Windows, платформа 1С установлена, comcntr.dll зарегистрирован):
    python tools/env_check.py <сервер> <база> <пользователь> [файл.json]
Пароль берётся из переменной окружения ONEC_PWD (по умолчанию пустой).
"""
import json
import os
import sys

import pythoncom
import win32com.client

RIGHTS = [
    "Администрирование",
    "АдминистрированиеДанных",
    "ОбновлениеКонфигурацииБазыДанных",
    "АдминистрированиеРасширенийКонфигурации",
    "ВнешнееСоединение",
    "ТолстыйКлиент",
    "ТонкийКлиент",
    "ВебКлиент",
    "ИнтерактивноеОткрытиеВнешнихОбработок",
    "ЖурналРегистрации",
    "МонопольныйРежим",
]

OBJECT_CLASSES = [
    "Catalogs",
    "Documents",
    "InformationRegisters",
    "AccumulationRegisters",
    "AccountingRegisters",
    "CalculationRegisters",
    "ChartsOfAccounts",
    "Reports",
    "DataProcessors",
    "HTTPServices",
    "WebServices",
    "Roles",
    "Subsystems",
]

BSP_MODULES = ["СтандартныеПодсистемыСервер", "ОбщегоНазначения", "УправлениеДоступом"]


def call(obj, name, *args):
    """Вызов метода 1С через позднее связывание (без этого win32com путает метод со свойством)."""
    obj._FlagAsMethod(name)
    return getattr(obj, name)(*args)


def safe(fn):
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001 - любая ошибка COM идёт в отчёт текстом
        return "ошибка: " + str(exc)[:200]


def main():
    if len(sys.argv) < 4:
        print(__doc__)
        return 2
    srv, ref, usr = sys.argv[1], sys.argv[2], sys.argv[3]
    out_file = sys.argv[4] if len(sys.argv) > 4 else None
    pwd = os.environ.get("ONEC_PWD", "")

    pythoncom.CoInitialize()
    connector = win32com.client.Dispatch("V83.COMConnector")
    conn = call(connector, "Connect", f'Srvr="{srv}";Ref="{ref}";Usr="{usr}";Pwd="{pwd}";')
    md = conn.Metadata
    text = lambda value: call(conn, "String", value)  # noqa: E731

    res = {"server": srv, "base": ref}
    res["config"] = {
        "name": safe(lambda: md.Name),
        "synonym": safe(lambda: md.Synonym),
        "version": safe(lambda: md.Version),
        "vendor": safe(lambda: md.Vendor),
        "compatibility_mode": safe(lambda: text(md.CompatibilityMode)),
        "interface_compatibility_mode": safe(lambda: text(md.InterfaceCompatibilityMode)),
        "default_run_mode": safe(lambda: text(md.DefaultRunMode)),
        "script_variant": safe(lambda: text(md.ScriptVariant)),
        "data_lock_control_mode": safe(lambda: text(md.DataLockControlMode)),
    }
    res["platform_of_com_client"] = safe(lambda: conn.NewObject("SystemInfo").AppVersion)
    res["object_counts"] = {
        cls: safe(lambda cls=cls: call(getattr(md, cls), "Count")) for cls in OBJECT_CLASSES
    }
    res["bsp_modules_present"] = {
        name: safe(lambda name=name: call(md.CommonModules, "Find", name) is not None)
        for name in BSP_MODULES
    }

    def current_user():
        user = call(conn.InfoBaseUsers, "CurrentUser")
        return {
            "name": user.Name,
            "password_is_set": bool(user.PasswordIsSet),
            "standard_authentication": bool(user.StandardAuthentication),
            "os_authentication": bool(user.OSAuthentication),
        }

    res["user"] = safe(current_user)

    def user_roles():
        roles = md.Roles
        names = []
        for i in range(call(roles, "Count")):
            name = call(roles, "Get", i).Name
            if call(conn, "IsInRole", name):
                names.append(name)
        return names

    res["user_roles"] = safe(user_roles)
    res["rights"] = {
        right: safe(lambda right=right: bool(call(conn, "AccessRight", right, md))) for right in RIGHTS
    }

    def extensions():
        arr = call(conn.ConfigurationExtensions, "Get")
        items = []
        for i in range(call(arr, "Count")):
            ext = call(arr, "Get", i)
            items.append(
                {
                    "name": safe(lambda: ext.Name),
                    "version": safe(lambda: ext.Version),
                    "active": safe(lambda: bool(ext.Active)),
                    "safe_mode": safe(lambda: text(ext.SafeMode)),
                    "purpose": safe(lambda: text(ext.Purpose)),
                }
            )
        return items

    res["extensions"] = safe(extensions)

    del md, conn, connector
    pythoncom.CoUninitialize()

    body = json.dumps(res, ensure_ascii=False, indent=2)
    if out_file:
        with open(out_file, "w", encoding="utf-8") as f:
            f.write(body)
    sys.stdout.reconfigure(encoding="utf-8")
    print(body)
    return 0


if __name__ == "__main__":
    sys.exit(main())
