# Отчёт по двум темам (проверено 25.12.2026)

Ссылка в ТЗ на главу 11 и статьи 86 и 89 Цифрового кодекса КР в целом верна, с одной оговоркой: трансграничную передачу регулирует ст. 89, а ст. 86 посвящена обработчику (обработке по поручению). По Telegram главное изменение: в Bot API появились нативные таблицы (rich messages).

## ЧАСТЬ 1. Telegram Bot API

**1. Версия**
- Текущая версия: Bot API 10.5 от 22 ноября 2026 г. Предыдущие: 10.4 (9.11.2026), 10.3 (24.08.2026). https://core.telegram.org/bots/api#recent-changes

**2. getUpdates**
- `offset`: "Must be greater by one than the highest among the identifiers of previously received updates". Обновление считается подтверждённым, когда getUpdates вызван с offset больше его update_id. https://core.telegram.org/bots/api#getupdates
- `limit`: "Values between 1-100 are accepted. Defaults to 100."
- `timeout`: "Defaults to 0, i.e. usual short polling. Should be positive; short polling should be used for testing purposes only."
- `allowed_updates`: пустой список даёт все типы, кроме chat_member, message_reaction, message_reaction_count. "If not specified, the previous setting will be used."
- С webhook одновременно нельзя: "two mutually exclusive ways of receiving updates"; "This method will not work if an outgoing webhook is set up." https://core.telegram.org/bots/api#getting-updates
- Хранение неполученных обновлений: "they will not be kept longer than 24 hours". https://core.telegram.org/bots/api#getting-updates
- Два экземпляра бота: в документации не описано. В исходном коде официального сервера второй long polling обрывается ошибкой 409: "Conflict: terminated by other getUpdates request; make sure that only one bot instance is running". https://github.com/tdlib/telegram-bot-api/blob/master/telegram-bot-api/Client.cpp

**3. Лимиты размера**
- Текст сообщения: "1-4096 characters after entities parsing". https://core.telegram.org/bots/api#sendmessage
- Подпись к файлу: "0-1024 characters after entities parsing". https://core.telegram.org/bots/api#senddocument
- Отправка файла: "Bots can currently send files of any type of up to 50 MB in size". При загрузке multipart: 10 МБ для фото, 50 МБ для остальных. https://core.telegram.org/bots/api#sending-files
- Excel нужно загружать как multipart: "In sendDocument, sending by URL will currently only work for .PDF and .ZIP files." https://core.telegram.org/bots/api#sending-files
- Скачивание: "For the moment, bots can download files of up to 20MB in size." Ссылка на файл действует не менее 1 часа. https://core.telegram.org/bots/api#getfile
- Локальный сервер Bot API: "Download files without a size limit", "Upload files up to 2000 MB", загрузка по локальному пути, HTTP-webhook, любой порт. https://core.telegram.org/bots/api#using-a-local-bot-api-server

**4. Лимиты частоты**
- Один чат: "In a single chat, avoid sending more than one message per second."
- Группа: "In a group, bots are not be able to send more than 20 messages per minute."
- Всего: "bots are not able to broadcast more than about 30 messages per second". https://core.telegram.org/bots/faq#my-bot-is-hitting-limits-how-do-i-avoid-this
- Платное повышение есть (Paid Broadcasts): до 1000 сообщений в секунду, 0.1 Stars за сообщение сверх 30 в секунду, параметр `allow_paid_broadcast`. https://core.telegram.org/bots/api#paid-broadcasts
- Условия включения в двух официальных местах расходятся:
  - API: "at least 10,000 Stars on its balance";
  - FAQ: "at least 100,000 Stars on its balance and at least 100,000 monthly active users". https://core.telegram.org/bots/faq#how-can-i-message-all-of-my-bots-subscribers-at-once
- Ошибка 429: в ответе `ok=false`, `error_code`, `description` и необязательное поле `parameters`. https://core.telegram.org/bots/api#making-requests
- `retry_after`: "In case of exceeding flood control, the number of seconds left to wait before the request can be repeated". https://core.telegram.org/bots/api#responseparameters
- Текст ошибки по исходному коду сервера: "Too Many Requests: retry after N", плюс `parameters.retry_after`. https://github.com/tdlib/telegram-bot-api/blob/master/telegram-bot-api/Query.cpp

**5. Кнопки**
- Inline-клавиатура: `InlineKeyboardMarkup`; лимит `callback_data`: "1-64 bytes". https://core.telegram.org/bots/api#inlinekeyboardbutton
- После нажатия нужно вызвать answerCallbackQuery, иначе клиент показывает индикатор ожидания. https://core.telegram.org/bots/api#callbackquery
- Reply-клавиатура: `ReplyKeyboardMarkup` с полями is_persistent, resize_keyboard, one_time_keyboard, input_field_placeholder (1-64 символа). https://core.telegram.org/bots/api#replykeyboardmarkup
- Команды: "At most 100 commands can be specified", есть области видимости (scope) и язык. https://core.telegram.org/bots/api#setmycommands
- Имя команды: "1-32 characters. Can contain only lowercase English letters, digits and underscores"; описание 1-256 символов. https://core.telegram.org/bots/api#botcommand
- Кнопка меню: `setChatMenuButton`, типы commands, web_app, default; по умолчанию открывает список команд. https://core.telegram.org/bots/api#menubutton

**6. Форматирование**
- Режимы `parse_mode`: MarkdownV2, HTML и устаревший Markdown ("This is a legacy mode"). https://core.telegram.org/bots/api#formatting-options
- Моноширинный текст: тег `<pre>` в HTML или тройные обратные кавычки в MarkdownV2. В обычных сообщениях тега таблицы нет: "Only the tags mentioned above are currently supported." https://core.telegram.org/bots/api#html-style
- Нативные таблицы есть в rich messages (метод `sendRichMessage`, добавлен в Bot API 10.1 от 11.06.2026). Синтаксис: Markdown-таблица или `<table>`. https://core.telegram.org/bots/api#rich-message-formatting-options
- Лимиты rich messages: "Up to 32768 UTF-8 characters", "Up to 500 blocks", "Up to 20 columns in a table"; "Table cells can contain only inline formatting." https://core.telegram.org/bots/api#rich-message-limits

**7. Группы**
- Privacy mode включён по умолчанию: "Privacy mode is enabled by default for all bots, except bots that were added to a group as admins". В этом режиме бот видит команды для него, ответы на свои сообщения и сообщения через него. https://core.telegram.org/bots/features#privacy-mode
- Всегда приходят: "All messages from private chats with users." https://core.telegram.org/bots/faq#what-messages-will-my-bot-get
- Тип чата: поле `chat.type`, "can be either “private”, “group”, “supergroup” or “channel”". https://core.telegram.org/bots/api#chat

**8. Идентификация и привязка**
- `user.id`: целое число, "at most 52 significant bits, so a 64-bit integer or double-precision float type is safe". https://core.telegram.org/bots/api#user
- Первым написать нельзя: "Bots can't start conversations with users. A user must either add them to a group or send them a message first." https://core.telegram.org/bots#how-are-bots-different-from-users
- Исключение с версии 10.5: владелец бота может пригласить до 10 пользователей ссылкой `t.me/botinvite/<bot_username>`, после чего "The bot can send messages to the invited users." https://core.telegram.org/bots/api#recent-changes
- Deep linking: ссылка `https://t.me/<bot>?start=<значение>`, бот получает сообщение `/start <значение>`. Документация прямо называет сценарий привязки аккаунта ("an authentication token to connect the user's Telegram account"). https://core.telegram.org/bots/features#deep-linking
- Ограничения параметра: "A-Z, a-z, 0-9, _ and - are allowed", "The parameter can be up to 64 characters long."

**9. Безопасность**
- Токен: "Keep your token secure and store it safely, it can be used by anyone to control your bot." https://core.telegram.org/bots/features#creating-a-new-bot
- При компрометации токен перевыпускается командой `/token` в BotFather. https://core.telegram.org/bots/features#generating-an-authentication-token
- Сквозное шифрование есть только в секретных чатах: "Server-client encryption is used in Cloud Chats (private and group chats), Secret Chats use an additional layer of client-client encryption." https://telegram.org/faq#q-so-how-do-you-encrypt-data
- Облачные чаты хранятся на серверах Telegram: "We store messages, photos, videos and documents from your cloud chats on our servers". https://telegram.org/privacy#3-3-1-cloud-chats
- Место хранения: "Cloud chat data is stored in multiple data centers around the globe that are controlled by different legal entities spread across different jurisdictions." https://telegram.org/faq#q-do-you-process-data-requests
- Для бота шифрование выполняет сервер Telegram: "Telegram's intermediary server handles all encryption and communication with the Telegram API." https://core.telegram.org/bots#how-do-bots-work

**Не подтверждено (тема 1)**
- Прямой фразы "чаты с ботами не шифруются сквозным шифрованием" в проверенных документах нет. Вывод следует из того, что сквозное шифрование описано только для секретных чатов.
- В какой стране хранятся данные пользователей из Кыргызстана: в политике указаны только Нидерланды для UK и ЕЭЗ. https://telegram.org/privacy#4-1-storing-data
- Какие версии клиентов Telegram отображают rich messages и таблицы.
- Какое из двух условий Paid Broadcasts актуально (10 000 или 100 000 Stars).
- Поведение при двух экземплярах и текст ошибки 429 взяты из исходного кода сервера, а не из документации.

## ЧАСТЬ 2. Цифровой кодекс Кыргызской Республики

**Источники.** База Минюста cbd.minjust.gov.kg с этого компьютера отдаёт 403 (curl, PowerShell и браузер). Тексты взяты с официального сайта регулятора, Государственного агентства по защите персональных данных (dpa.gov.kg, раздел "Документы"). Статьи 50, 63, 86 и 89 сверены с PDF-копией страницы Минюста на FAOLEX, расхождений нет. https://faolex.fao.org/docs/pdf/kyr241874.pdf

**1. Принятие и вступление в силу**
- Цифровой кодекс КР от 31 июля 2025 года № 178, принят Жогорку Кенешем 18 июня 2025 года. https://dpa.gov.kg/Home/GetMaterialContent?id=ff84db30f2744f7fa80c37ed8eb5a1b0 (адрес в базе Минюста: https://cbd.minjust.gov.kg/3-48/edition/35412/ru)
- Введён Законом КР от 31.07.2025 № 179: "по истечении шести месяцев со дня официального опубликования". Закон опубликован в "Эркин-Тоо" 5 августа 2025 года № 58 (3714). https://dpa.gov.kg/Home/GetMaterialContent?id=748d76c9de264617979dd1108e9a3d62
- Календарная дата: регулятор пишет "вступившему в силу с февраля 2026 года" (https://dpa.gov.kg/ru). Дату 5 февраля 2026 года называет ICNL (неофициальный источник). https://www.icnl.org/post/news/kyrgyzstans-digital-code-understanding-and-complying-with-personal-data-provisions
- Утратили силу (ст. 2 Закона № 179, 32 пункта), в том числе:
  - Закон "Об информации персонального характера" от 14.04.2008 № 58 и поправки к нему;
  - законы "Об электрической связи", "Об электронном управлении", "Об электронной подписи";
  - Закон "О биометрической регистрации граждан".
- Переходные положения (ст. 3 Закона № 179): кодекс распространяется на правоотношения, возникшие после введения в действие; прочие акты применяются "в части, не противоречащей Цифровому кодексу". В самом кодексе это глава 24 (ст. 198-200).

**2. Глава 11, статьи 86 и 89**
- Глава 11 называется "Обработка персональных данных", статьи 77-91: принципы (78), основания и согласие (79), специальные категории (80), обработчик (86), защита (88), трансграничная передача (89), регулятор (90).
- Ст. 86 "Участие обработчика" регулирует обработку по поручению, а не трансграничную передачу:
  - ч. 1: обработчик действует "в соответствии с правовым актом или договором с их владельцем";
  - ч. 2: "Владелец записей обязан обеспечить соблюдение обработчиком требований настоящего Кодекса";
  - ч. 3: привлечь другого обработчика можно только с "предварительного письменного разрешения владельца записей";
  - ч. 4: в договоре обязательны период, характер и цель обработки, тип данных и категории субъектов, обработка "только на основании письменных распоряжений владельца записей", ограничение доступа, процедуры исправления и удаления, учёт операций;
  - ч. 5: регулятор публикует типовые формы договора.
- Ст. 89 "Трансграничная передача" действительно о передаче персональных данных за рубеж (содержание в пункте 3).
- Определение (ст. 1, п. 75): "трансграничная передача персональных данных - передача персональных данных владельцам записей, находящимся под юрисдикцией других государств".
- Смежные нормы: ст. 1 (п. 36 "обработчик", п. 42 "персональные данные"), ст. 50, ст. 63, ст. 79, ст. 88.

**3. Условия трансграничной передачи (ст. 89)**
- Ч. 1-2: регулятор утверждает перечень государств с адекватной защитой; передача в такие государства "не может быть запрещена или ограничена".
- Ч. 3: владелец записей "обязан до начала осуществления трансграничной передачи персональных данных убедиться", что государство включено в перечень.
- Ч. 4: в государства вне перечня передача возможна в шести случаях:
  - согласие субъекта "на трансграничную передачу его персональных данных";
  - международный договор;
  - закон КР (оборона, безопасность, конституционный строй);
  - заключение или исполнение договора, стороной или выгодоприобретателем которого является субъект;
  - защита жизни и здоровья при невозможности получить согласие;
  - условия договора между владельцами записей или владельцем и обработчиком, обеспечивающие адекватную защиту; такие условия "определяются отраслевым регулятором".
- Ч. 5: "В случае трансграничной передачи персональные данные обрабатываются в соответствии с законодательством страны, в которую они переданы."
- Перечень стран: порядок его ведения утверждён приказом агентства № 39 от 27.07.2026. https://dpa.gov.kg/Home/ContentFile/0487a2def0cf4b698e4bdba29c102360
- Переходная норма этого порядка: "До утверждения перечня" передача идёт "на основании договорных обязательств между владельцем (владельцами) персональных записей и обработчиком" либо в иных случаях ст. 89; уровень защиты по договору "не ниже уровня, установленного законодательством Кыргызской Республики".
- Состояние на 25.12.2026: в данных карты на главной странице агентства 195 государств. Статус "Соответствует" только у Кыргызстана, у остальных 194 (включая США, Китай, Нидерланды, Россию, Казахстан) "Не соответствует"; записи датированы 20.02.2026. https://dpa.gov.kg/ru
- Типовая форма договора владельца с обработчиком утверждена приказом № 50 от 14.09.2026. В приложении 1 указываются юрисдикции, облачные сервисы, субобработчики и правовое основание трансграничной передачи. https://dpa.gov.kg/Home/ContentFile/51bb35ca90fa4348b774273f9519d35a
- Согласие (ст. 79): должно быть "добровольным, конкретным, информированным и сознательным". Оно ничтожно, если запрос не выделен из других или направлен при наличии иных оснований обработки.
- Уведомление регулятора о самой передаче в ст. 89 не предусмотрено. Об инциденте владелец уведомляет регулятора "не позднее чем через 72 часа", обработчик уведомляет владельца "не позднее чем через 48 часов" (ст. 63, ч. 5-6).
- Локализация: общей нормы о хранении персональных данных только в КР в кодексе не найдено. Ст. 31, ч. 5: владелец "определяет место их обработки по своему выбору, за исключением случаев, когда место обработки... прямо предусмотрено законом".
- Прочие обязанности владельца:
  - ответственность за соблюдение принципов (ст. 78, ч. 7);
  - ответственное лицо при числе работников более десяти, учёт операций, обучение (ст. 88);
  - информирование субъекта о местах обработки и получателях данных (ст. 73).
- Разъяснение агентства в пересказе СМИ (неофициальный источник, 09.12.2026): зарубежные CRM и облака "само по себе не запрещено", перед передачей в ИИ-сервисы данные рекомендуют обезличивать. https://24.kg/article/biznesu-razuyasnili-novye-trebovaniya-po-zashite-personalnyh-dannyh

**4. Обезличивание**
- Нормы есть. Ст. 50, ч. 1: "Цифровые записи, не содержащие идентификаторы, считаются обезличенными"; обезличивание проводится так, "чтобы для владельца записей была уничтожена связь между этими цифровыми записями и этим принципалом данных".
- Ст. 54, ч. 3: права принципала данных прекращаются при таком обезличивании.
- Прямой нормы "обезличенные данные не являются персональными" в кодексе нет. Определение: "персональные данные - цифровые данные, содержащие информацию персонального характера", то есть информацию о лице, которое можно идентифицировать, в том числе "в совокупности с другой информацией, к которой владелец записей имеет доступ или может его получить" (ст. 1, п. 21 и 42).
- При этом ст. 50, ч. 2 обязывает владельца обезличенных записей, обрабатывающего их в исследовательских целях, "соблюдать требования настоящего Кодекса, относящиеся к обработке персональных записей".
- Типовая форма договора регулятора (п. 7.8-7.9): псевдонимизация с сохранением ключа "не признается обезличиванием"; если повторная идентификация возможна, данные "продолжают считаться персональными данными".

**5. Ответственность**
- Действует ст. 228-11 Кодекса о правонарушениях, введённая Законом КР от 9 октября 2026 года № 150 (опубликован 13.10.2026, вступил в силу через 10 дней). Этим же законом отменены статьи 413-2 - 413-5. https://dpa.gov.kg/Home/GetMaterialContent?id=eee9bddb6c554650af47c1e841554803
- Штрафы в расчётных показателях (физические / должностные / юридические лица):

| Нарушение | Первое | Повторное в течение года |
|---|---|---|
| Требования к обработке и защите | 25 / 100 / 650 | 75 / 300 / 1200 |
| Данные детей и специальные категории | 75 / 200 / 800 | 150 / 400 / 1400 |
| Трансграничная передача с нарушением требований | 75 / 175 / 650 | 150 / 350 / 1200 |

- По пересчёту СМИ 650 показателей равны 65 000 сомов (неофициальный источник). https://economist.kg/vlast/2026/10/13/personalnye-dannye-shtrafy-140-tys-2.md
- Ст. 228-3 (Закон № 180 от 31.07.2025): отказ в информации, исправлении или удалении данных, 20 показателей для физических и 50 для юридических лиц. https://dpa.gov.kg/Home/GetMaterialContent?id=a1bd8299f25a4a8592fe1aa5ae0eac08
- Ст. 68 кодекса: убытки возмещаются по гражданскому законодательству, моральный вред возмещается отдельно.

**Не подтверждено (тема 2)**
- Текст напрямую в базе Минюста не проверен (403). На копии регулятора нет пометок о редакциях, поэтому не установлено, менялся ли сам кодекс после 31.07.2025. Закон № 101 от 02.07.2026 найден, но его полный текст недоступен.
- Точная дата вступления в силу (5 или 6 февраля 2026 года) официальным текстом не названа.
- Отдельный акт регулятора с "необходимыми условиями договора" по п. 6 ч. 4 ст. 89 не найден; есть только типовая форма договора с обработчиком.
- Решений агентства о признании какого-либо государства адекватным на сайте не найдено. Формально утверждённого перечня, кроме данных карты, не обнаружено.
- Требования о локализации в других законах и подзаконных актах (например, постановление Кабинета Министров от 02.06.2026 № 384) не проверялись.
- Устные разъяснения агентства об ИИ-сервисах известны только из СМИ; в новости на dpa.gov.kg этих деталей нет.
- Уголовная ответственность (ст. 190 УК) упомянута только в обзоре ICNL, по официальному тексту не проверена.
- Сайты kenesh.kg и president.kg не открывались: реквизиты и тексты взяты с сайта регулятора.

Очищенный текст кодекса сохранён во временной папке (может быть очищена): `C:\Users\User\AppData\Local\Temp\claude\s\295574756794\scratchpad\out\code_clean.txt`