"""ИИ-провайдеры: кому разрешено отправлять данные из базы.

Клиент задаёт список IMCP_ALLOWED_PROVIDERS. Для своих вызовов (бот, команда ask) провайдера знаем точно.
MCP-клиент называет себя сам, модель не сообщает: провайдер определяется по имени клиента, поэтому список
для MCP это правило для честных клиентов, а не защита от подделки имени. Защита от чужих: токен и сеть.
"""
from __future__ import annotations

# Код: (название, где обрабатываются данные)
PROVIDERS: dict[str, tuple[str, str]] = {
    "anthropic": ("Claude (Anthropic)", "США"),
    "openai": ("ChatGPT (OpenAI)", "США"),
    "google": ("Gemini (Google)", "США"),
    "deepseek": ("DeepSeek", "Китай"),
    "local": ("Локальная модель", "свой сервер, данные не уходят"),
}

# Начало имени, которым клиент MCP представляется при подключении.
_CLIENT_NAMES = (
    ("claude", "anthropic"),
    ("anthropic", "anthropic"),
    ("openai", "openai"),
    ("chatgpt", "openai"),
    ("codex", "openai"),
    ("gemini", "google"),
    ("google", "google"),
    ("deepseek", "deepseek"),
)


def provider_of_client(client: str, extra: dict[str, str] | None = None) -> str:
    """Код провайдера по имени клиента. Пустая строка: неизвестен (например, LM Studio или свой клиент)."""
    name = client.strip().lower()
    if extra and name in extra:
        return extra[name]
    for prefix, provider in _CLIENT_NAMES:
        if name.startswith(prefix):
            return provider
    return ""
