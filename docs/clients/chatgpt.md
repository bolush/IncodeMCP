# Подключение ChatGPT

Нужен [шлюз](../gateway.md) с публичным адресом. Статический токен ChatGPT не принимает, только OAuth.

- Тарифы: Business, Enterprise и Edu, только сайт chatgpt.com, с телефона нельзя. В Business подключают администраторы и владельцы.
  [Источник](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt).

1. В настройках шлюза: `IMCP_ALLOWED_PROVIDERS` содержит `openai`, список адресов ChatGPT скачан, см. [шлюз](../gateway.md).
2. На сайте откройте chatgpt.com/plugins, «плюс», «Add custom MCP server».
3. Адрес: `https://mcp.example.com/mcp`, авторизация OAuth.
4. Откроется страница шлюза, введите код от администратора.
5. Спросите: «Какая конфигурация 1С подключена?».

Все наши инструменты помечены «только чтение» (`readOnlyHint`), поэтому подтверждение как для записи не требуется
([источник](https://developers.openai.com/api/docs/guides/developer-mode)).
Отдельные инструменты `search` и `fetch` для обычной работы не нужны, для режима deep research они не сделаны.

Состояние: по документации. На настоящем ChatGPT не проверено: нужны домен и подписка Business.
