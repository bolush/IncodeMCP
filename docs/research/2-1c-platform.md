# Проверка фактов о платформе 1С:Предприятие 8.3.27

Большинство фактов подтверждено официальными источниками. Не подтверждены три ключевых для проекта вещи: минимальный режим совместимости основной конфигурации, работа расширения в конфигурациях на обычных формах и права для пакетной загрузки расширения.

**Источники и обозначения**
- **V8U**: сводный файл изменений версий 8.3.1-8.3.27, открыт: https://downloads.v8.1c.ru/content/Platform/8_3_27_1859/1cv8upd_8_3_27_1859.htm. «V8U, 8.3.N» означает раздел «Версия 8.3.N».
- **ИТС/N**: документация 8.3.27, https://its.1c.ru/db/v8327doc/content/N/hdoc. Полный текст глав закрыт подпиской ИТС (HTTP 401). Русские цитаты взяты из открытых фрагментов поиска по сайту, поэтому короткие.
- **KD/…** и **KA/…**: официальный английский перевод документации 8.3.27 (1C International), открыт. Полный URL = префикс + хвост.
  - KD = `https://kb.1ci.com/1C_Enterprise_Platform/Guides/Developer_Guides/1C_Enterprise_Developer_Guide/8.3.27/`
  - KA = `https://kb.1ci.com/1C_Enterprise_Platform/Guides/Administrator_Guides/Administrator_Guide_File_Mode/8.3.27/`
- **FAQ**: официальные ответы по лицензированию, https://v8.1c.ru/predpriyatie/questions_licence.htm

## 1. С какой версии что может содержать расширение

**Коротко.** HTTP-сервис: платформа 8.3.7. Собственные роли и общие модули: 8.3.9. Собственные регистры сведений, справочники, документы: 8.3.11, и режим совместимости расширения должен быть выше 8.3.10. Минимальный режим совместимости основной конфигурации официально не найден.

- **Расширения появились в 8.3.6**, тогда же отчёты и обработки: «…(не затрагивающие структур данных)… В расширении реализована возможность модификации форм, создания отчетов и обработок, создания новых подсистем». V8U, 8.3.6.
- **HTTP-сервис: 8.3.7** (в блоге: 8.3.7.1759): «В расширении конфигурации реализована возможность создавать WS-ссылки, XDTO-пакеты, Web-сервисы и HTTP-сервисы. Реализована возможность публикации интернет-сервисов расширения на веб-сервере». V8U, 8.3.7; https://wonderland.v8.1c.ru/blog/web-i-http-servisy-v-rasshireniyakh/
- **Режим совместимости расширения: свойство с 8.3.8**: «Реализовано свойство расширения конфигурации РежимСовместимостиРасширенияКонфигурации…». V8U, 8.3.8.
  - Возможность, несовместимую с этим режимом, сохранить нельзя: «…the infobase configuration will not be saved…». KD/`Chapter_30._Configuration_extension/30.4._Extension_objects/30.4.1._Extension_properties/`
- **Собственные роли: 8.3.9** (8.3.9.1818): «Реализована возможность создания собственных ролей в расширении конфигурации». V8U, 8.3.9; https://wonderland.v8.1c.ru/blog/razvitie-mekhanizma-rasshireniy/
  - В 8.3.27 роли назначаются и интерактивно: «…both interactively and using 1C:Enterprise language».
  - Собственная роль не даёт прав корневого элемента конфигурации: «A native role does not allow you to set access rights that are bound to the root configuration item».
  - Схема основных ролей действует при режиме совместимости расширения 8.3.14 и выше.
  - Все три пункта: KD/`Chapter_30._Configuration_extension/30.4._Extension_objects/30.4.7._Access_rights/30.4.7.1._General_information/`
- **Общие модули: 8.3.9**: «В расширении конфигурации реализована возможность создавать общие модули». V8U, 8.3.9.
- **Собственные регистры сведений, справочники, документы, планы обмена: 8.3.11**: «При удалении расширения, все данные, которые были внесены в собственные объекты расширения, будут удалены из информационной базы». V8U, 8.3.11.
  - Порог по режиму совместимости расширения: «With version 8.3.10: Adding custom catalogs and information registers… Extension compatibility mode is used. An action is not supported». KD/`Appendix_6._System_behavior_specifics_in_different_modes/6.3._Extension_compatibility_mode_specifics/`
- **Остальные объекты по версиям платформы** (V8U, соответствующие разделы):
  - 8.3.12: перечисления;
  - 8.3.13: регистры накопления, бухгалтерии, расчёта, планы счетов;
  - 8.3.16: «констант; функциональных опций…; критериев отбора»;
  - 8.3.17: подписки на события;
  - 8.3.23: «…возможность создания собственных регламентных заданий».
- **Не поддерживаются** собственные разделители, хранилища настроек, языки; «Changing the structure of registers of all types is not supported». KD/`Chapter_30._Configuration_extension/30.1._General_information/30.1.3._Specifics_and_limitations/`
- **Корневой URL HTTP-сервиса должен быть уникален**: «Расширения, в которых существуют HTTP-сервисы, у которых значение свойства Корневой URL нарушает уникальность, не подключаются». ИТС/75, фрагмент поиска.
- **Режим совместимости основной конфигурации** копируется в расширение при создании. С 8.3.15 он не контролируется: «При создании нового расширения, свойство расширения Режим совместимости больше не является контролируемым свойством». V8U, 8.3.15.
  - Английский текст 8.3.27 по-прежнему называет его контролируемым. KD/`Chapter_30._Configuration_extension/30.2._Managing_extensions/30.2.1._In_Designer_mode/30.2.1.2._Creating_an_extension/`

## 2. Базовые версии

**Коротко.** В базовой версии не работают ни расширения, ни интернет-сервисы, ни веб-клиент, ни внешнее соединение, ни клиент-сервер. Исключение одно: исправления, подписанные ключом поставщика.

- **Ограничения базовой лицензии**: «Client/server mode is not supported… Internet services cannot be provided. Web client mode is not supported. External connection mode is not supported. Extensions are not supported». KA/`Chapter_1._System_and_hardware_requirements/1.6._Platform_and_licensing_options/1.6.3._License_types/1.6.3.2._Client_license/`
  - По-русски: «Базовая лицензия. … Не поддерживается работа с расширениями», «Не поддерживается предоставление интернет-сервисов». ИТС/100, фрагмент поиска.
- **Исключение**: «You can use the extension in the base configuration only if the extension is signed with the same base configuration key. This is only allowed for error fixing extensions (patches) that are supplied by the configuration provider». KD, 30.1.3 (URL выше). Появилось в 8.3.15 вместе с командой `/SignCfg` (V8U, 8.3.15).
- **Лицензионная сторона**: «Для базовых версий предусмотрено только подключение официальных обновлений конфигураций, выпускаемых разработчиком». FAQ, вопрос VII.6-47.

## 3. Обычные формы и режим совместимости 8.2.x

**Коротко.** Прямого официального утверждения, что расширение нельзя подключить к конфигурации на обычных формах или в режиме 8.2.x, не найдено. Официально сказано только, что модули обычных форм и обычного приложения не расширяются. Запасной путь без расширения: стандартный интерфейс OData, он работает и в старых режимах совместимости.

- **Модули обычного приложения не заимствуются**: «Не поддерживается возможность заимствования модулей обычных форм и модуля обычного приложения». V8U, 8.3.9.
- **«Основной режим запуска» копируется в расширение как контролируемое свойство**: «…Default run mode, Use purposes, Main language, Interface compatibility mode, and Compatibility mode. The same properties are marked as controlled». KD, 30.2.1.2 (URL выше).
  - Несовпадение контролируемого свойства блокирует подключение. Значит, для универсального расширения этот контроль нужно учитывать.
- **HTTP-сервисы как объект: с 8.3.5**: «Реализована возможность прикладному разработчику создавать HTTP-сервисы в прикладном решении». V8U, 8.3.5.
- **OData: с 8.3.5**, в старых режимах отдаёт все объекты: «В режиме совместимости с версией 8.3.4 с помощью интерфейса OData доступны все объекты конфигурации, поддерживаемые данным механизмом». V8U, 8.3.5.
  - В документации: «…version 8.3.4 (and earlier) compatibility mode…». KD/`Chapter_17._Integration_with_external_systems/17.4._Standard_OData_interface/17.4.12._Publishing_the_standard_OData_interface/`
  - Публикация: элемент `<standardOData enable="true">` в default.vrd; без него интерфейс недоступен. KA/`Appendix_3._Description_and_location_of_internal_files/3.21._default.vrd/3.21.11.__standardOData_/`
- **Другие способы**: веб-сервисы и COM, «COM is available only on Windows». KD/`Chapter_17._Integration_with_external_systems/17.1._General_information/`
- **Неофициальные источники** (только наводка):
  - сообщение платформы «Структура данных не поддерживает хранение расширений. Необходимо отключить режим совместимости» при режиме 8.3.5 и ниже: forum.infostart.ru, тема 137425;
  - «расширения не работают с обычными формами»: https://qna.habr.com/q/1096230.

## 4. Лицензии

**Коротко.** Технически вызов HTTP-сервиса клиентскую лицензию не занимает; в клиент-серверном варианте нужна серверная. Юридически фирма «1С» требует клиентскую лицензию на каждое рабочее место, с которого идёт доступ к данным.

- **Клиентская лицензия не нужна**: «…фоновых заданий не требуется клиентских лицензий. Однако если информационная база, которая предоставляет интернет-сервисы, работает в клиент-серверном варианте, необходимо наличие серверной лицензии для работы сервера «1С:Предприятия»». ИТС/109, фрагмент поиска.
  - Английский текст: KA/`Chapter_10._Protection_against_unauthorized_use__features_and_settings/10.2._HASP_security_system/10.2.5._Monitoring_client_licenses/10.2.5.8._Internet_services__background_jobs/`
- **Это только техническая сторона**: «This chapter describes only the technical aspects of licensing… a different number of licenses may be required». KA/`Chapter_10._Protection_against_unauthorized_use__features_and_settings/10.1._General_information/`
- **Юридическая сторона** (FAQ, вопрос IX.3-59): «…каждое рабочее место, с которого тем или иным способом осуществляется доступ к данным информационной базы «1С:Предприятия 8», должно быть обеспечено отдельной клиентской лицензией».
  - Там же: веб-сервисы «предметом для отдельного лицензирования не являются».
  - Вопрос IX.1-57: средства, уменьшающие число прямых пользователей, «не уменьшает количества требуемых лицензий».
- **Повторное использование сеансов: с 8.3.9**, для сервисов расширений с 8.3.11: «Для Web-сервисов и HTTP-сервисов, являющихся собственными объектами расширения конфигурации, реализована поддержка повторного использования сеансов». V8U, 8.3.9 и 8.3.11.
  - Режимы и заголовок `IBSession`: KD/`Chapter_17._Integration_with_external_systems/17.7._Reusing_Internet_service_sessions/`
  - В default.vrd: `reuseSessions` (по умолчанию `autouse`), `sessionMaxAge` (20 секунд).
- **ПРОФ и КОРП**: в ПРОФ нет профилей безопасности, фонового обновления конфигурации, более 500 сеансов на базу. Сервер МИНИ: «No more than 5 concurrent client sessions». KA/`Chapter_1._System_and_hardware_requirements/1.6._Platform_and_licensing_options/1.6.3._License_types/1.6.3.3._Server_license/`
- **Отдельной лицензии на веб-сервер** или модуль расширения веб-сервера в разделах 1.6.3 и главе 10 нет. Это отсутствие упоминания, а не прямое утверждение.

## 5. Пакетный режим конфигуратора

**Коротко.** Все команды принимают `-Extension <имя>`. Флажками «Безопасный режим» и «Защита от опасных действий» пакетный режим конфигуратора не управляет; это умеет ibcmd, но его нельзя применять к базе под работающим кластером.

Синтаксис из KA/`Appendix_7._Startup_command-line_options_of_1C_Enterprise/7.4._Running_Designer_in_batch_mode/7.4.4._Configurations_and_extensions/`:

```
/LoadCfg <файл cf/cfe> [-Extension <имя>]
/DumpCfg <файл cf/cfe> [-Extension <имя>]
/UpdateDBCfg [-Dynamic<Mode>] [-BackgroundStart] ... [-WarningsAsErrors] [-Server] [-v1|-v2] [-Extension <имя>] [-SessionTerminate <disable|force>]
/DumpDBCfgList [-Extension <имя>] [-AllExtensions]
/DumpConfigToFiles <каталог> [-Format <mode>] [-Extension <имя>] [-AllExtensions] [-update] [-force] ...
/LoadConfigFromFiles <каталог> [-Extension <имя>] [-AllExtensions] -files "<files>" -listFile <listFile> -Format <mode> [-updateConfigDumpInfo] [-NoCheck] ...
/DeleteCfg [-Extension <имя>] [-AllExtensions]
/CheckCanApplyConfigurationExtensions [-Extension <имя>] [-AllZones] [-Z <разделители>]
```

- **`/LoadCfg` создаёт расширение**: «If the extension does not exist in the infobase at the time of import, it is created with the specified name».
- **`/UpdateDBCfg` можно ставить в той же строке** после `/LoadCfg` и `/LoadConfigFromFiles`: «You can use /UpdateDBCfg after the following options…».
- **`-Extension` и `-AllExtensions` вместе нельзя**; код возврата 0 при успехе, иначе 1. KA/`Appendix_7._Startup_command-line_options_of_1C_Enterprise/7.4._Running_Designer_in_batch_mode/7.4.1._General_information/`
- **Пример**, собранный мной из документированных ключей (в документации такой строки нет):
  `1cv8 DESIGNER /S сервер\база /N имя /P пароль /LoadCfg ext.cfe -Extension ИмяРасш /UpdateDBCfg -Extension ИмяРасш /Out log.txt /DisableStartupDialogs`
- **Флажки безопасности в ibcmd**: `ibcmd infobase config extension update --name=<имя> --active=<yes|no> --safe-mode=<yes|no> --unsafe-action-protection=<yes|no> --security-profile-name=<имя>`.
  - Там же `config load|apply|export|import --extension=<имя>` и `extension create|info|list|delete`.
  - KA/`Appendix_4._Startup_command_lines_of_system_components_and_description_of_additional_utilities/4.10._Standalone_server_administration_utility__ibcmd_/4.10.4._infobase_mode/4.10.4.8._config_group_commands/`
- **Запрет ibcmd для базы под кластером**: «…с информационными базами, которые в данный момент работают под управлением кластера серверов… Попытки такого использования могут приводить к разрушению базы данных». ИТС/106, фрагмент поиска; KA/`Chapter_7.Standalone_server/7.2._Specifics_and_limitations/`
- **Программный путь**: `РасширенияКонфигурации.Создать()` и `Записать()`. KD/`Chapter_30._Configuration_extension/30.8._Operating_with_extensions_from_1C_Enterprise_language/`
  - Для смены настроек безопасного режима нужно право «Администрирование». KD/`Chapter_30._Configuration_extension/30.6._Security_profiles/`

## 6. Веб-публикация

**Коротко.** Поддерживаются IIS и Apache. HTTP-сервисы расширений по умолчанию не публикуются: нужен `publishExtensionsByDefault="true"` или ручное перечисление в default.vrd. Аутентификация: Basic, ОС, с 8.3.21 токены JWT.

- **Веб-серверы**: «Apache HTTP Server версий 2.0, 2.2, 2.4. … Microsoft Internet Information Services (IIS) версий 5.1, 6.0, 7.0, 7.5, 8.0, 8.5, 10.0». ИТС/100, фрагмент поиска; KA/`Chapter_1._System_and_hardware_requirements/1.3._Supported_web_servers/`
- **webinst**: `webinst [-publish]|-delete <-iis|-apache2|-apache22|-apache24> -wsdir <вирт. каталог> -dir <физ. каталог> -connstr <строка соединения> -confpath <httpd.conf> -descriptor <шаблон vrd> [-osauth]`. KA/`Appendix_4._Startup_command_lines_of_system_components_and_description_of_additional_utilities/4.14._Web_server_publishing_utility__webinst_/`
- **Требования к публикации** (KA/`Chapter_8.Setting_up_web_services_for_1C_Enterprise/8.2._General_requirements/`):
  - нужны права администратора и поддержка ISAPI;
  - версия webinst равна версии сервера, разрядность модуля равна разрядности веб-сервера;
  - IIS: только Default Web Site и DefaultAppPool, иначе вручную.
- **Платформа должна стоять на машине веб-сервера**: «Публикация возможна только в том случае, если «1С:Предприятие» расположено на компьютере с веб-сервером». ИТС/107, фрагмент поиска. Нужен компонент «Модули расширения веб-сервера» (ИТС/101).
- **Веб-сервер и кластер на разных машинах** упоминаются как штатный случай: «Если веб-сервер, с опубликованной информационной базой, и кластер серверов «1С:Предприятия» расположены на разных компьютерах… работа аутентификации Windows возможна только по протоколу Kerberos». ИТС/125, фрагмент поиска.
- **HTTP-сервисы в default.vrd** (KA/`Appendix_3._Description_and_location_of_internal_files/3.21._default.vrd/3.21.4.__httpServices_/3.21.4.1._General_element_description_and_attributes/`):
  - `publishByDefault`, по умолчанию true;
  - `publishExtensionsByDefault`: «Default value: false (HTTP service extension operation is prohibited)»;
  - вложенные `<service name rootUrl enable reuseSessions sessionMaxAge>`.
- **В диалоге публикации сервисы расширений не видны**: «HTTP services that are located in the connected extensions are not displayed in this table and can be published only by editing the default.vrd file manually». Есть флажок «Publish extensions HTTP services by default». KA/`Chapter_8.Setting_up_web_services_for_1C_Enterprise/8.3._Publication_types/8.3.2._Publish_dialog_box/8.3.2.2._Main_tab/`
- **Аутентификация** (KA/`Chapter_8.Setting_up_web_services_for_1C_Enterprise/8.9._Safety_while_using_Internet_services/8.9.1._Authentication/`):
  - на веб-сервере: анонимная, Basic, ОС;
  - «In case of anonymous authentication on a web server, 1C:Enterprise will request Basic authentication»;
  - имя и пароль в UTF-8.
- **JWT: с 8.3.21**: «Реализована возможность использовать JWT-токен (стандарт RFC 7519) для авторизации в Интернет-сервисах…». V8U, 8.3.21.
  - Настройка: `<accessTokenAuthentication>` внутри `<httpServices>`. KA/`Appendix_3._Description_and_location_of_internal_files/3.21._default.vrd/3.21.14.__accessTokenAuthentication_/3.21.14.1._Element_description/`
  - Для доступа извне документация советует асимметричные алгоритмы (RS256).
- **Имя и пароль в vrd допускаются**: «In the connection string you can specify user login and password. In this case, the connection to the infobase will be performed on behalf of the specified user… `Usr=Seller;Pwd=123;`». Предостережений рядом нет. KA/`Appendix_3._Description_and_location_of_internal_files/3.21._default.vrd/3.21.2.__point___root_element_/`
- **HTTPS**: «HTTP is not recommended… It is strongly recommended that you use HTTPS instead». KA, 8.2 (URL выше).

## 7. Права пользователя для загрузки и обновления расширения

**Коротко.** Единого официального перечня прав для `/LoadCfg -Extension` и `/UpdateDBCfg -Extension` не найдено. Подтверждено следующее (описание прав: KD/`Appendix_5._Access_rights_description/`, рус. ИТС/90).

- **«Обновление конфигурации базы данных»**: при обновлении на сервере достаточно только его: «…только при наличии права ОбновлениеКонфигурацииБазыДанных, без установленного права Администрирование». ИТС/47, фрагмент поиска.
  - В пакетном режиме этому соответствует `-Server`: «Update is performed on the server». Отсюда следует, что без `-Server` нужно ещё и «Администрирование».
- **«Администрирование»** нужно, чтобы указать профиль безопасности и менять настройки безопасного режима: «…обладал правом Администрирование (в дополнение к праву АдминистрированиеРасширенийКонфигурации…)». ИТС/75, фрагмент поиска.
- **«Администрирование расширений конфигурации»** относится к режиму «1С:Предприятие»: «Управляет доступом к интерфейсу управления расширениями (как интерактивному, так и программному) в режиме «1С:Предприятие». В безопасном режиме администрирование расширений невозможно». ИТС/90, фрагмент поиска.
- **Права на объекты после установки**:
  - на собственные объекты расширения права дают роли расширения независимо от профиля безопасности;
  - в файловой базе в безопасном режиме расширить права на объекты основной конфигурации нельзя.
  - KD/`Chapter_30._Configuration_extension/30.4._Extension_objects/30.4.7._Access_rights/30.4.7.4._Extending_user_rights_and_security_profiles/`

## Не подтверждено официальными источниками

1. **Минимальный режим совместимости основной конфигурации** для подключения расширения. В главе 30, приложениях о режимах совместимости и V8U утверждения нет. Наводка с форума: при 8.3.5 и ниже расширение не сохраняется.
2. **Подключение расширения к конфигурации на обычных формах** и публикация HTTP-сервиса из него. Есть только косвенные официальные факты и неофициальные отрицательные отзывы. Нужна проверка на стенде.
3. **Режим совместимости расширения для ролей, констант, регламентных заданий**. Пороги описаны только для 8.3.7 и 8.3.10; для остального известна лишь версия платформы.
4. **Противоречие о контролируемости свойства «Режим совместимости»**: V8U 8.3.15 против английского текста 30.2.1.2. Русский текст закрыт подпиской ИТС.
5. **Расширение прав без профиля безопасности в клиент-серверной базе**. Английский текст 30.4.7.4: «…without using a security profile, then role extension is not allowed». Возможна ошибка перевода; русский текст закрыт подпиской ИТС. Для ПРОФ это существенно: профилей безопасности там нет.
6. **Права для запуска конфигуратора и для `/LoadCfg -Extension`**. Безопасное предположение: пользователь с правами «Администрирование» и «Обновление конфигурации базы данных».
7. **Состояние флажков безопасности у расширения, созданного через `/LoadCfg`**. В документации не найдено.
8. **Отсутствие отдельной лицензии на веб-сервер**. Основано только на отсутствии упоминаний.
9. **OpenID для HTTP-сервисов**. В разделе 8.9.1 его нет; OpenID описан для входа клиентских приложений.
10. **Создание HTTP-сервиса в самой конфигурации при режиме совместимости ниже 8.3.5**. Не найдено.
11. **Применимость ibcmd к базам с обычным приложением**. Документация говорит только об автономном сервере: «can maintain only managed application infobases».

Файлы проекта, серверы и хранилище не затрагивались. Скачанные тексты и вспомогательные скрипты лежат во временной папке `C:\Users\User\AppData\Local\Temp\claude\s\295574756794\scratchpad\` (подпапки `its`, `upd`, `lic`, `tools`).