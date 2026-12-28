"""Список баз владельца и выбор базы по тексту сообщения.

Базу выбирает этот код, а не модель: модель получает инструменты только одной, уже выбранной базы.
Файл списка: *.local.json, пример в docs/telegram-owner.md. Связь с базой: обычный файл настроек прокси.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from incode_mcp.config import ConfigError, Settings, read_env_file

_BASE = r"баз(?:а|у|е|ы|ой)\b"
_SWITCH = r"(?:открой(?:те)?|переключи(?:сь|тесь)?|перейди(?:те)?|выбери(?:те)?|зайди(?:те)?|возьми(?:те)?)"
_NUMBER_WORDS = ("перв", "втор", "трет", "четв[её]рт", "пят", "шест", "седьм", "восьм", "девят", "десят")
_FILLER = {"и", "на", "в", "к", "с", "из", "по", "базу", "базе", "база", "базой", "базы", "пожалуйста", "номер", "теперь"}


@dataclass(frozen=True)
class Base:
    number: int
    name: str
    title: str
    aliases: tuple[str, ...]
    settings: Settings

    @property
    def label(self) -> str:
        """Надпись на кнопке выбора."""
        return f"{self.number}. {self.name}"


@dataclass(frozen=True)
class Mention:
    """Что сказано о базе в сообщении."""

    bases: tuple[Base, ...] = ()
    unknown: str = ""  # назвали базу, которой нет в списке
    only_switch: bool = False  # кроме выбора базы, в сообщении ничего нет


class Bases:
    def __init__(self, items: list[Base]) -> None:
        if not items:
            raise ConfigError("Список баз пуст")
        self._items = sorted(items, key=lambda base: base.number)

    def __iter__(self) -> Any:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)

    @property
    def only(self) -> Base | None:
        return self._items[0] if len(self._items) == 1 else None

    def by_name(self, name: str) -> Base | None:
        return next((base for base in self._items if base.name == name), None)

    def by_number(self, number: int) -> Base | None:
        return next((base for base in self._items if base.number == number), None)

    def listing(self) -> str:
        return "\n".join(base.label + (f" - {base.title}" if base.title else "") for base in self._items)

    def choice(self, text: str) -> Base | None:
        """Ответ на вопрос «какая база?»: кнопка, номер, имя или другое название."""
        text = _plain(text).strip(" .")
        for base in self._items:
            if text in {_plain(base.label), _plain(base.name), str(base.number), *map(_plain, base.aliases)}:
                return base
        return None

    def mention(self, text: str) -> Mention:
        """Имя базы узнаётся в любом месте. Другие названия и номера только рядом со словом «база» или после
        «открой», «переключись на»: иначе «долг Октана» незаметно сменил бы базу."""
        plain = _plain(text)
        found: dict[int, Base] = {}
        unknown = ""
        rest = plain

        def note(match: re.Match[str], base: Base | None, said: str) -> None:
            nonlocal unknown, rest
            if base is not None:
                found[base.number] = base
            elif not unknown:
                unknown = said
            rest = rest.replace(match.group(0), " ")

        for base in self._items:
            for match in re.finditer(rf"(?<!\w){_loose(base.name)}(?!\w)", plain):
                note(match, base, "")
            for alias in base.aliases:
                word = rf"[«\"]?{_loose(_stem(alias))}\w{{0,3}}[»\"]?(?!\w)"
                for pattern in (rf"\b{_BASE}\s+{word}", rf"(?<!\w){word}\s+{_BASE}", rf"\b{_SWITCH}\s+(?:(?:на|в)\s+)?{word}"):
                    for match in re.finditer(pattern, plain):
                        note(match, base, "")
        for pattern in (rf"\b{_BASE}\s*(?:№|номер|n|#)?\s*(\d{{1,3}})(?!\w)(?!\s+(?:кварт|месяц|год|недел|дн))", rf"(?<![\w.,])(\d{{1,3}})(?:-?(?:я|ю|й|ей|ой|ую))?\s+{_BASE}"):
            for match in re.finditer(pattern, plain):
                note(match, self.by_number(int(match.group(1))), match.group(1))
        for index, stem in enumerate(_NUMBER_WORDS, 1):
            for match in re.finditer(rf"\b{stem}\w{{1,3}}\s+{_BASE}|\b{_BASE}\s+{stem}\w{{1,3}}\b", plain):
                note(match, self.by_number(index), str(index))
        if not found and not unknown:
            named = re.search(rf"\b{_SWITCH}\s+(?:(?:на|в)\s+)?{_BASE}\s+[«\"]?([\w-]+)[»\"]?", plain)
            if named and named.group(1) not in _FILLER:
                note(named, None, named.group(1))
        words = [word for word in re.findall(r"\w+", re.sub(rf"\b{_SWITCH}(?!\w)", " ", rest)) if word not in _FILLER]
        return Mention(tuple(found.values()), unknown, bool(found or unknown) and not words)


def load_bases(path: str | Path) -> Bases:
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError:
        raise ConfigError(f"Не удалось прочитать список баз {path}") from None
    except ValueError as exc:
        raise ConfigError(f"Список баз {path}: ошибка в записи JSON, {str(exc)[:80]}") from None
    entries = raw.get("bases") if isinstance(raw, dict) else None
    if not isinstance(entries, list) or not entries:
        raise ConfigError(f"Список баз {path}: нужен непустой список bases")
    items = [_base(entry, position, path.parent) for position, entry in enumerate(entries, 1)]
    _check_unique("номер", [str(base.number) for base in items])
    _check_unique("название", [_plain(word) for base in items for word in {base.name, *base.aliases}])
    # Один адрес у двух баз означал бы, что под двумя именами показаны одни и те же данные.
    _check_unique("адрес базы", [base.settings.onec_url.lower() for base in items], secret=True)
    return Bases(items)


def _base(entry: Any, position: int, folder: Path) -> Base:
    where = f"Список баз, запись {position}"
    if not isinstance(entry, dict):
        raise ConfigError(f"{where}: нужен объект с полями number, name, env_file")
    number, name, env_file = entry.get("number"), str(entry.get("name") or "").strip(), str(entry.get("env_file") or "").strip()
    aliases = entry.get("aliases") or []
    if not isinstance(number, int) or isinstance(number, bool) or not 1 <= number <= 999:
        raise ConfigError(f"{where}: number должен быть числом от 1 до 999")
    if not re.fullmatch(r"[\w .-]{2,40}", name) or name.isdigit():
        raise ConfigError(f"{where}: name от 2 до 40 знаков, буквы, цифры, пробел, точка, дефис, подчёркивание")
    if not isinstance(aliases, list) or not all(isinstance(word, str) and len(word.strip()) >= 2 for word in aliases):
        raise ConfigError(f"{where}: aliases это список слов от 2 знаков")
    if not env_file:
        raise ConfigError(f"{where}: не задан env_file, файл настроек связи с базой")
    try:
        # Только файл, без переменных окружения: одна общая переменная направила бы все базы по одному адресу.
        settings = Settings.from_env(read_env_file(str(folder / env_file)))
    except ConfigError as exc:
        raise ConfigError(f"База {name}: {exc}") from None
    if not settings.read_only:
        raise ConfigError(f"База {name}: IMCP_READ_ONLY=0 здесь недопустим, бот работает только на чтение")
    if settings.onec_ca_file and not Path(settings.onec_ca_file).is_absolute():
        settings = replace(settings, onec_ca_file=str(folder / settings.onec_ca_file))
    return Base(number, name, str(entry.get("title") or "").strip()[:80], tuple(word.strip() for word in aliases), settings)


def _check_unique(what: str, values: list[str], secret: bool = False) -> None:
    for value in values:
        if values.count(value) > 1:
            raise ConfigError(f"Список баз: повторяется {what}" + ("" if secret else f" «{value}»"))


def _plain(text: str) -> str:
    return " ".join(text.lower().replace("ё", "е").split())


def _loose(name: str) -> str:
    """TEST_NUR узнаётся и как «test nur», и как «test-nur»."""
    return r"[\s_-]?".join(re.escape(part) for part in re.split(r"[\s_-]+", _plain(name)) if part)


def _stem(alias: str) -> str:
    """«тестовая» узнаётся и в «открой тестовую базу»."""
    return re.sub(r"(?:ая|яя|ый|ий|ой|ое|[аяоеьыи])$", "", _plain(alias)) if len(alias) >= 5 else alias
