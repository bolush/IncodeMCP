"""Обезличивание текста из базы до отправки в ИИ-модель и в Telegram.

Первый рубеж стоит в расширении 1С: ссылки на физлиц, сотрудников и пользователей заменяются условными
именами, закрытые объекты и реквизиты не отдаются. Здесь второй рубеж: персональные данные, набранные
обычным текстом в наименованиях, комментариях и назначениях платежа.

Одинаковое значение получает одинаковое условное имя, поэтому группировки и сравнения остаются верными.
Ключ случайный, живёт только в памяти процесса и нигде не хранится: восстановить значение по имени нельзя.
Поиск идёт по образцам, поэтому полной гарантии он не даёт: см. docs/security.md.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from typing import Any

from .names import FIRST_NAMES

# Имена полей и объектов метаданных, ссылки и служебные значения. Всё остальное в ответе проверяется.
SERVICE_KEYS = frozenset({"columns", "report", "note", "access_note", "object", "register", "ref", "name", "mode", "date_from", "date_to"})

_REF = re.compile(r"^[А-Яа-яЁёA-Za-z]+\.[\w]+(?:\.[\w]+)?:[0-9a-fA-F-]{36}$")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2})?$")

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# ПИН гражданина: пол (1, 2, у иностранцев другие цифры), дата рождения ДДММГГГГ, ещё 5 цифр.
# ИНН организации начинается с нуля и сюда не попадает.
_PIN = re.compile(r"(?<!\d)[1-4](?:0[1-9]|[12]\d|3[01])(?:0[1-9]|1[0-2])(?:19|20)\d{2}\d{5}(?!\d)")
_GAP = r"[\s\-()]{0,3}"
_PHONE = re.compile(
    r"(?<![\w+])(?:"
    rf"\+\d{{1,3}}(?:{_GAP}\d){{9,11}}"  # международный вид с плюсом
    rf"|996(?:{_GAP}\d){{9}}"  # код страны без плюса
    rf"|0{_GAP}[2-9](?:{_GAP}\d){{8}}"  # 0555 12-34-56, 0 (312) 12 34 56
    r"|8[\s-]?\(?7\d{2}\)?[\s-]?\d{3}[\s-]\d{2}[\s-]\d{2}"  # 8 (7xx) 123-45-67
    r")(?!\d)"
)
_PASSPORT = re.compile(r"(?<![A-Za-zА-Яа-я])(?:ID|AN|AC|АН|АС|ІD)\s?(?:№|N)?\s?\d{7}(?!\d)")
_PASSPORT_WORD = re.compile(r"(?i)(паспорт\w*[^\d\n]{0,25})([A-ZА-Я]{0,2}\s?\d{6,9})(?!\d)")

_CAP = r"(?:[А-ЯЁҢӨҮ][а-яёңөү]+(?:-[А-ЯЁҢӨҮ][а-яёңөү]+)?|[А-ЯЁҢӨҮ]{2,}(?:-[А-ЯЁҢӨҮ]{2,})?)"
_B, _E = r"(?<![\wёЁ])", r"(?![\wёЁ])"
_PATRONYMIC = (
    r"(?:[А-ЯЁҢӨҮ][а-яёңөү]*(?:(?:ович|евич|ьич)(?:а|у|ем|ом|е)?|(?:овн|евн|ичн)(?:а|ы|е|у|ой))"
    r"|[А-ЯЁҢӨҮ]+(?:(?:ОВИЧ|ЕВИЧ|ЬИЧ)(?:А|У|ЕМ|ОМ|Е)?|(?:ОВН|ЕВН|ИЧН)(?:А|Ы|Е|У|ОЙ)))"
)
_KIN = r"(?:[Уу]улу|[Кк]ызы|[Оо]глу|[Оо]глы|[Гг]ызы|[Тт]егин|УУЛУ|КЫЗЫ|ОГЛУ|ОГЛЫ|ГЫЗЫ|ТЕГИН)"
_INITIAL = r"[А-ЯЁҢӨҮ]\."

_FULL_NAME = re.compile(rf"{_B}{_CAP}\s+{_CAP}\s+{_PATRONYMIC}{_E}")
_NAME_PATRONYMIC = re.compile(rf"{_B}{_CAP}\s+{_PATRONYMIC}(?:\s+{_CAP})?{_E}")
_KIN_NAME = re.compile(rf"{_B}(?:{_CAP}\s+){{1,2}}{_KIN}(?:\s+{_CAP})?{_E}")
_SURNAME_INITIALS = re.compile(rf"{_B}{_CAP}\s+{_INITIAL}(?:\s?{_INITIAL})?(?![\wёЁ])")
_INITIALS_SURNAME = re.compile(rf"{_B}{_INITIAL}\s?(?:{_INITIAL}\s?)?{_CAP}{_E}")
_SOLE_TRADER = re.compile(
    rf"(?<![\wёЁ])((?:ИП|ЧП|И/П|Ч/П|[Ии]ндивидуальный предприниматель|[Чч]астный предприниматель|[Гг]лава КХ|КХ)[\s«\"]+)"
    rf"({_CAP}(?:\s+{_CAP}){{0,2}})"
)
_PAIR = re.compile(rf"(?=(?<![\wёЁ-])({_CAP})\s+({_CAP})(?![\wёЁ-]))")
_LEGAL_BEFORE = re.compile(r"(?:ОсОО|ООО|ОАО|ЗАО|АО|ТОО|ОО|ОФ|Банк|им\.|имени|ул\.|улица|пр\.|проспект)[\s«\"]*$")


class Anonymizer:
    """Заменяет персональные данные в ответе инструмента условными именами."""

    def __init__(self, key: bytes | None = None) -> None:
        self._key = key or secrets.token_bytes(32)

    def clean_result(self, result: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Возвращает копию ответа без персональных данных и число замен."""
        counter = [0]
        return self._walk(result, counter), counter[0]

    def clean_text(self, text: str) -> str:
        return self._text(text, [0])

    def _walk(self, value: Any, counter: list[int]) -> Any:
        if isinstance(value, str):
            return self._text(value, counter)
        if isinstance(value, list):
            return [self._walk(item, counter) for item in value]
        if isinstance(value, dict):
            return {key: item if key in SERVICE_KEYS else self._walk(item, counter) for key, item in value.items()}
        return value

    def _text(self, text: str, counter: list[int]) -> str:
        if len(text) < 5 or _REF.match(text) or _ISO_DATE.match(text):
            return text

        def token(kind: str, value: str) -> str:
            counter[0] += 1
            normal = re.sub(r"[\s\-().+]+", " ", value).strip().lower().replace("ё", "е")
            digest = hmac.new(self._key, f"{kind}:{normal}".encode(), hashlib.sha256).hexdigest()
            return f"[{kind} {digest[:6]}]"

        def whole(kind: str):
            return lambda match: token(kind, match.group(0))

        text = _EMAIL.sub(whole("e-mail"), text)
        text = _PIN.sub(whole("ПИН"), text)
        text = _PASSPORT_WORD.sub(lambda m: m.group(1) + token("паспорт", m.group(2)), text)
        text = _PASSPORT.sub(whole("паспорт"), text)
        text = _PHONE.sub(whole("телефон"), text)
        text = _SOLE_TRADER.sub(lambda m: m.group(1) + token("ФИО", m.group(2)), text)
        for pattern in (_FULL_NAME, _NAME_PATRONYMIC, _KIN_NAME, _SURNAME_INITIALS, _INITIALS_SURNAME):
            text = pattern.sub(whole("ФИО"), text)
        return self._pairs(text, token)

    @staticmethod
    def _pairs(text: str, token: Any) -> str:
        """Пара «Фамилия Имя» без отчества: одно из слов должно быть известным именем."""
        parts: list[str] = []
        position = 0
        for match in _PAIR.finditer(text):
            start, end = match.start(1), match.end(2)
            if start < position:
                continue
            first, second = (_normal(match.group(group)) for group in (1, 2))
            if first not in FIRST_NAMES and second not in FIRST_NAMES:
                continue
            if not (_like_surname(second) if first in FIRST_NAMES else _like_surname(first)):
                if not (first in FIRST_NAMES and second in FIRST_NAMES):
                    continue
            if _LEGAL_BEFORE.search(text[:start]):
                continue
            parts += [text[position:start], token("ФИО", text[start:end])]
            position = end
        return "".join(parts) + text[position:] if parts else text


_SURNAME = re.compile(
    r"(?:ов|ев|ин|ын|ова|ева|ина|ына|ский|ская|цкий|цкая|енко|чук|юк|ян|дзе|швили|баев|беков|алиев|"
    r"ову|еву|ову|овой|евой|овым|евым)$"
)


def _normal(word: str) -> str:
    return word.lower().replace("ё", "е")


def _like_surname(word: str) -> bool:
    return len(word) > 3 and _SURNAME.search(word) is not None
