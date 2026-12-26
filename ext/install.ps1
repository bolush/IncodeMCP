<#
Установка Incode MCP в одну базу 1С. Нужен конфигуратор 1С и администратор этой базы.

    powershell -NoProfile -ExecutionPolicy Bypass -File install.ps1 -Server 1c-server -Base buh -Url https://1c.firma.local:8443/imcp

Что делает, только в указанной базе:
  1. Ставит расширение IncodeMCP из файла IncodeMCP.cfe, лежащего рядом, и показывает, что добавилось в базу.
  2. Создаёт пользователя 1С для ИИ (-AiUser, по умолчанию imcp_ai) со случайным паролем, ролью сервиса и ролью
     просмотра (-ReadRole, по умолчанию ТолькоПросмотр). Где такой роли нет, например в Управлении торговлей 11,
     укажите роли и маски через запятую: -ReadRole 'Чтение*,БазовыеПраваБСП,БазовыеПраваУТ'.
     Роли с правом «Администрирование» не выдаются.
     Если в базе включены ограничения на уровне записей, нужен ещё ключ -AccessGroup: он заводит карточку в справочнике
     «Пользователи», профиль и группу доступа «Incode MCP: чтение». Без них 1С не отдаст данные.
  3. С ключом -Bot создаёт служебного пользователя Telegram-бота imcp_bot.
  4. Пишет готовые настройки прокси в файл imcp.env рядом со скриптом. Файл доступен только вам и администраторам:
     перенесите его к прокси.
Повторный запуск обновляет расширение. Существующих пользователей не меняет, новый пароль даёт ключ -NewPassword.

Типовую конфигурацию, другие базы и веб-сервер не меняет.
Откат: та же команда с -Undo (удаляет расширение и этих двух пользователей, карточку, профиль и группу помечает на удаление).

Конфигуратор этой базы должен быть закрыт. Пароль администратора 1С спрашивается на экране и никуда не записывается.
Файловая база: -File C:\Bases\buh вместо -Server и -Base.
Версия конфигуратора должна совпадать с версией сервера 1С. По умолчанию берётся самая новая из установленных,
другую задаёт ключ -Version, например -Version 8.3.24.1586.
#>
param(
    [string]$Server = 'localhost',
    [string]$Base,
    [string]$File,
    [string]$User = 'Администратор',
    [string]$AiUser = 'imcp_ai',
    [string]$ReadRole = 'ТолькоПросмотр',
    [string]$Url,
    [string]$Version = '8.3.*',
    [switch]$AccessGroup,
    [switch]$Bot,
    [switch]$NewPassword,
    [switch]$Undo,
    [int]$TimeoutSec = 900
)

$ErrorActionPreference = 'Stop'
$ExtensionName = 'IncodeMCP'
$ServiceRole = 'imcp_ИспользованиеСервиса'
$BotRole = 'imcp_СлужбаБота'
$SettingsRole = 'СохранениеДанныхПользователя'
$BotUser = 'imcp_bot'
$AiTitle = 'Incode MCP: доступ ИИ'
$GroupTitle = 'Incode MCP: чтение'
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Cfe = Join-Path $Here "$ExtensionName.cfe"
$EnvFile = Join-Path $Here 'imcp.env'
$failed = $false

function Write-Step([string]$text) { Write-Output ''; Write-Output "=== $text ===" }

function Get-ComValue($object, [string]$name) {
    # Запятая: иначе PowerShell разворачивает коллекции 1С в массив.
    , [System.__ComObject].InvokeMember($name, [Reflection.BindingFlags]::GetProperty, $null, $object, $null)
}
function Set-ComValue($object, [string]$name, $value) {
    [void][System.__ComObject].InvokeMember($name, [Reflection.BindingFlags]::SetProperty, $null, $object, @($value))
}
function Invoke-ComMethod($object, [string]$name, [object[]]$arguments) {
    , [System.__ComObject].InvokeMember($name, [Reflection.BindingFlags]::InvokeMethod, $null, $object, $arguments)
}

function Read-Log([string]$path) {
    if (-not (Test-Path $path)) { return '' }
    $bytes = [IO.File]::ReadAllBytes($path)
    if ($bytes.Length -eq 0) { return '' }
    try { return (New-Object Text.UTF8Encoding($false, $true)).GetString($bytes).TrimStart([char]0xFEFF).Trim() }
    catch { return [Text.Encoding]::GetEncoding(1251).GetString($bytes).Trim() }
}

function Invoke-Designer([string]$title, [string[]]$tail) {
    $log = Join-Path $env:TEMP "imcp_install_$PID.log"
    if (Test-Path $log) { Remove-Item -LiteralPath $log -Force }
    if ($File) { $connection = @('/F', """$File""") } else { $connection = @('/S', """$Server\$Base""") }
    $arguments = @('DESIGNER') + $connection + @('/N', """$User""", '/P', """$script:Password""") + $tail +
        @('/Out', """$log""", '/DisableStartupDialogs', '/DisableStartupMessages')
    $process = Start-Process -FilePath $Platform -ArgumentList $arguments -PassThru
    $null = $process.Handle
    if (-not $process.WaitForExit($TimeoutSec * 1000)) {
        Stop-Process -Id $process.Id -Force
        throw "$title : не завершилось за $TimeoutSec с"
    }
    $text = Read-Log $log
    if (Test-Path $log) { Remove-Item -LiteralPath $log -Force }
    if ($process.ExitCode -ne 0) { throw "$title : код $($process.ExitCode). $text" }
    Write-Output "$title : готово"
    # Файл журнала конфигуратора подробный: показываем только то, что меняется в структуре базы, и предупреждения.
    $text -split "`r?`n" | Where-Object { $_ -match '^(Новый объект|Измен|Удал)|ошиб|предупрежд' } | ForEach-Object { Write-Output "   $_" }
}

function Connect-Base {
    if ($File) { $target = "File=""$File"";" } else { $target = "Srvr=""$Server"";Ref=""$Base"";" }
    $quoted = $script:Password.Replace('"', '""')
    $connector = New-Object -ComObject 'V83.COMConnector'
    return $connector.Connect($target + "Usr=""$User"";Pwd=""$quoted"";")
}

function New-Password {
    $bytes = New-Object byte[] 24
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    return 'Imcp-' + [Convert]::ToBase64String($bytes).Replace('+', '-').Replace('/', '_') + '-9z'
}

# Роли конфигурации по имени или маске, кроме ролей с правом «Администрирование».
function Get-Roles($connection, [string]$mask) {
    $metadata = Get-ComValue $connection 'Metadata'
    $all = Get-ComValue $metadata 'Roles'
    $found = @()
    for ($i = 0; $i -lt (Invoke-ComMethod $all 'Count' @()); $i++) {
        $role = Invoke-ComMethod $all 'Get' @($i)
        $name = Get-ComValue $role 'Name'
        if ($name -notlike $mask) { continue }
        if (Invoke-ComMethod $connection 'AccessRight' @('Administration', $metadata, $role)) {
            Write-Host "   ВНИМАНИЕ: роль $name даёт право «Администрирование», не выдаю"; continue
        }
        $found += $role
    }
    if ($found.Count -eq 0) { Write-Host "   ВНИМАНИЕ: роли $mask в этой конфигурации нет, доступа к данным не будет. См. docs/install.md, «Роли»" }
    elseif ($found.Count -eq 1) { Write-Host "   роль $(Get-ComValue $found[0] 'Name')" }
    else { Write-Host "   роли $mask : $($found.Count)" }
    return $found
}

# Возвращает пароль нового пользователя или пустую строку, если пользователь уже есть.
function Add-ServiceUser($connection, [string]$name, [string]$title, [string[]]$roleNames) {
    $users = Get-ComValue $connection 'InfoBaseUsers'
    $account = Invoke-ComMethod $users 'FindByName' @($name)
    if ($null -ne $account -and -not $NewPassword) {
        Write-Host "$name : уже есть, не меняю"
        return ''
    }
    $password = New-Password
    if ($null -eq $account) {
        $account = Invoke-ComMethod $users 'CreateUser' @()
        Set-ComValue $account 'Name' $name
        Set-ComValue $account 'FullName' $title
        Set-ComValue $account 'OSAuthentication' $false
        Set-ComValue $account 'ShowInList' $false
        $roles = Get-ComValue $account 'Roles'
        foreach ($mask in $roleNames) {
            foreach ($role in @(Get-Roles $connection $mask)) { [void](Invoke-ComMethod $roles 'Add' @($role)) }
        }
        Write-Host "$name : создан"
    } else { Write-Host "$name : задан новый пароль" }
    Set-ComValue $account 'StandardAuthentication' $true
    Set-ComValue $account 'Password' $password
    [void](Invoke-ComMethod $account 'Write' @())
    return $password
}

function Invoke-Query($connection, [string]$text, [hashtable]$parameters = @{}) {
    $query = Invoke-ComMethod $connection 'NewObject' @('Query')
    Set-ComValue $query 'Text' $text
    foreach ($name in $parameters.Keys) { [void](Invoke-ComMethod $query 'SetParameter' @($name, $parameters[$name])) }
    return , (Invoke-ComMethod (Invoke-ComMethod $query 'Execute' @()) 'Unload' @())
}

# Элемент справочника по наименованию: существующий или новый.
function Get-CatalogObject($connection, [string]$catalog, [string]$title) {
    $table = Invoke-Query $connection "ВЫБРАТЬ Т.Ссылка ИЗ Справочник.$catalog КАК Т ГДЕ Т.Наименование = &Имя" @{ 'Имя' = $title }
    if ((Invoke-ComMethod $table 'Count' @()) -gt 0) {
        $item = Invoke-ComMethod (Invoke-ComMethod (Invoke-ComMethod $table 'Get' @(0)) 'Get' @(0)) 'GetObject' @()
        Set-ComValue $item 'DeletionMark' $false  # после -Undo элемент помечен на удаление
        return $item
    }
    $item = Invoke-ComMethod (Get-ComValue (Get-ComValue $connection 'Catalogs') $catalog) 'CreateItem' @()
    Set-ComValue $item 'Description' $title
    return $item
}

# Включены ли в базе ограничения доступа на уровне записей (подсистема «Управление доступом» БСП).
function Test-RecordLevelAccess($connection) {
    try { return [bool](Invoke-ComMethod (Get-ComValue (Get-ComValue $connection 'Constants') 'ОграничиватьДоступНаУровнеЗаписей') 'Get' @()) }
    catch { return $false }
}

# Карточка пользователя, профиль и группа доступа: то же, что администратор делает в «Настройки пользователей и прав».
function Add-AccessGroup($connection, [string]$login, [string[]]$roleNames) {
    $account = Invoke-ComMethod (Get-ComValue $connection 'InfoBaseUsers') 'FindByName' @($login)
    $card = Get-CatalogObject $connection 'Пользователи' $AiTitle
    $link = Invoke-ComMethod $connection 'NewObject' @('Structure')
    $values = [ordered]@{ 'Действие' = 'Записать'; 'УникальныйИдентификатор' = (Get-ComValue $account 'UUID'); 'Имя' = $login
        'СтандартнаяАутентификация' = $true; 'ПоказыватьВСпискеВыбора' = $false }
    foreach ($name in $values.Keys) { [void](Invoke-ComMethod $link 'Insert' @($name, $values[$name])) }
    [void](Invoke-ComMethod (Get-ComValue $card 'AdditionalProperties') 'Insert' @('ОписаниеПользователяИБ', $link))
    [void](Invoke-ComMethod $card 'Write' @())

    $profile = Get-CatalogObject $connection 'ПрофилиГруппДоступа' $GroupTitle
    $rows = Get-ComValue $profile 'Роли'
    [void](Invoke-ComMethod $rows 'Clear' @())
    $common = Get-ComValue $connection 'ОбщегоНазначения'
    foreach ($mask in $roleNames) {
        foreach ($role in @(Get-Roles $connection $mask)) {
            Set-ComValue (Invoke-ComMethod $rows 'Add' @()) 'Роль' (Invoke-ComMethod $common 'ИдентификаторОбъектаМетаданных' @($role))
        }
    }
    # Без видов доступа 1С молча скрывает партнёров, склады и расчёты, и ИИ ответит «долгов нет».
    $kinds = Invoke-Query $connection 'ВЫБРАТЬ РАЗЛИЧНЫЕ Т.ВидДоступа ИЗ Справочник.ПрофилиГруппДоступа.ВидыДоступа КАК Т'
    $rows = Get-ComValue $profile 'ВидыДоступа'
    [void](Invoke-ComMethod $rows 'Clear' @())
    for ($i = 0; $i -lt (Invoke-ComMethod $kinds 'Count' @()); $i++) {
        $row = Invoke-ComMethod $rows 'Add' @()
        Set-ComValue $row 'ВидДоступа' (Invoke-ComMethod (Invoke-ComMethod $kinds 'Get' @($i)) 'Get' @(0))
        Set-ComValue $row 'Предустановленный' $true
        Set-ComValue $row 'ВсеРазрешены' $true
    }
    [void](Invoke-ComMethod $profile 'Write' @())

    $group = Get-CatalogObject $connection 'ГруппыДоступа' $GroupTitle
    Set-ComValue $group 'Профиль' (Get-ComValue $profile 'Ref')
    $rows = Get-ComValue $group 'Пользователи'
    [void](Invoke-ComMethod $rows 'Clear' @())
    Set-ComValue (Invoke-ComMethod $rows 'Add' @()) 'Пользователь' (Get-ComValue $card 'Ref')
    [void](Invoke-ComMethod $group 'Write' @())
    Write-Output "Карточка «$AiTitle», профиль и группа доступа «$GroupTitle» записаны, видов доступа: $(Invoke-ComMethod $kinds 'Count' @()), все значения разрешены"
    Write-Output 'Права на записи 1С может пересчитывать фоновым заданием «Обновление доступа на уровне записей». Пока оно не закончится, ИИ видит не всё.'
}

function Remove-AccessGroup($connection) {
    foreach ($pair in @(@('ГруппыДоступа', $GroupTitle), @('ПрофилиГруппДоступа', $GroupTitle), @('Пользователи', $AiTitle))) {
        try { $table = Invoke-Query $connection "ВЫБРАТЬ Т.Ссылка ИЗ Справочник.$($pair[0]) КАК Т ГДЕ Т.Наименование = &Имя И НЕ Т.ПометкаУдаления" @{ 'Имя' = $pair[1] } }
        catch { continue }  # в конфигурации нет такого справочника
        if ((Invoke-ComMethod $table 'Count' @()) -eq 0) { continue }
        $item = Invoke-ComMethod (Invoke-ComMethod (Invoke-ComMethod $table 'Get' @(0)) 'Get' @(0)) 'GetObject' @()
        [void](Invoke-ComMethod $item 'SetDeletionMark' @($true))
        Write-Output "Справочник.$($pair[0]), «$($pair[1])» : помечен на удаление"
    }
}

function Remove-ServiceUser($connection, [string]$name) {
    $account = Invoke-ComMethod (Get-ComValue $connection 'InfoBaseUsers') 'FindByName' @($name)
    if ($null -eq $account) { Write-Output "$name : не найден"; return }
    [void](Invoke-ComMethod $account 'Delete' @())
    Write-Output "$name : удалён"
}

function Save-Settings([hashtable]$values) {
    $lines = @('# Настройки прокси Incode MCP. Здесь пароль: в git и в почту не отправлять. Все параметры: .env.example')
    foreach ($name in $values.Keys | Sort-Object) { $lines += "$name=$($values[$name])" }
    $lines += '# Каким ИИ разрешено отправлять данные: anthropic, openai, google, deepseek, local.', 'IMCP_ALLOWED_PROVIDERS=anthropic',
        '# Сертификат веб-сервера 1С, если он внутренний:', '# IMCP_ONEC_CA_FILE=C:\IncodeMCP\cert.pem', 'IMCP_AUDIT_FILE=logs/imcp-audit.jsonl'
    [IO.File]::WriteAllText($EnvFile, '')
    # Сначала права, потом пароль. SID администраторов: имя группы зависит от языка Windows.
    & icacls.exe $EnvFile /inheritance:r /grant:r "$([Security.Principal.WindowsIdentity]::GetCurrent().Name):F" '*S-1-5-32-544:F' /Q | Out-Null
    [IO.File]::WriteAllLines($EnvFile, [string[]]$lines, (New-Object Text.UTF8Encoding($false)))
    Write-Output "Настройки прокси: $EnvFile"
}

# --- проверки до начала ---
if (-not $File -and -not $Base) { throw 'Укажите базу: -Base ИмяБазы' }
if ($Url -and $Url -notmatch '^https://[^/]+/.+') { throw '-Url: адрес публикации вида https://сервер:порт/imcp' }
if (-not $Undo -and -not (Test-Path $Cfe)) { throw "Рядом со скриптом нет файла $ExtensionName.cfe" }
$Platform = Get-ChildItem "$env:ProgramFiles\1cv8\$Version\bin\1cv8.exe" -ErrorAction SilentlyContinue |
    Sort-Object { [version]$_.Directory.Parent.Name } | Select-Object -Last 1 -ExpandProperty FullName
if (-not $Platform) { throw "Не найдена платформа 1С $Version с конфигуратором" }
$comReady = $null -ne [Type]::GetTypeFromProgID('V83.COMConnector')

Write-Output "База: $(if ($File) { $File } else { "$Server\$Base" }), платформа: $Platform"
if ($env:IMCP_ADMIN_PWD) { $script:Password = $env:IMCP_ADMIN_PWD } else {
    $secure = Read-Host "Пароль пользователя 1С «$User»" -AsSecureString
    $script:Password = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
}

if ($script:Password.Contains('"')) { throw 'Пароль с кавычками конфигуратор из командной строки не принимает. Временно задайте пароль без кавычек.' }

try {
    if ($Undo) {
        Write-Step 'Откат'
        if ($comReady) {
            $connection = Connect-Base
            Remove-AccessGroup $connection
            foreach ($name in $AiUser, $BotUser) { Remove-ServiceUser $connection $name }
            [void][Runtime.InteropServices.Marshal]::ReleaseComObject($connection); $connection = $null
            [GC]::Collect(); [GC]::WaitForPendingFinalizers()
        } else { Write-Output "Пользователей $AiUser и $BotUser удалите в конфигураторе" }
        try { Invoke-Designer 'Удаление расширения' @('/DeleteCfg', '-Extension', $ExtensionName) }
        catch {
            # Повторный откат: расширения уже нет, это не ошибка.
            if ($_.Exception.Message -notmatch 'расширение конфигурации с .*не (найдено|существует)') { throw }
            Write-Output "Расширение $ExtensionName : не найдено"
        }
        if (Test-Path $EnvFile) { Remove-Item -LiteralPath $EnvFile -Force; Write-Output 'Файл imcp.env удалён' }
    } else {
        Write-Step 'Расширение'
        Invoke-Designer 'Загрузка' @('/LoadCfg', """$Cfe""", '-Extension', $ExtensionName)
        Invoke-Designer 'Применение к базе' @('/UpdateDBCfg', '-Extension', $ExtensionName)
        Invoke-Designer 'Проверка модулей' @('/CheckModules', '-Server', '-ExtendedModulesCheck', '-Extension', $ExtensionName)

        Write-Step 'Пользователи'
        if (-not $comReady) {
            Write-Output "COM-соединитель 1С не зарегистрирован. Создайте пользователя $AiUser сами: пароль, роли $ServiceRole и $ReadRole. См. docs/install.md, «Роли»."
        } else {
            $connection = Connect-Base
            $metadata = Get-ComValue $connection 'Metadata'
            $aiRoles = @($ServiceRole) + @($ReadRole -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ })
            $values = @{ IMCP_ONEC_URL = $(if ($Url) { $Url.TrimEnd('/') + '/hs/imcp' } else { 'https://СЕРВЕР/ПУБЛИКАЦИЯ/hs/imcp' }) }
            $password = Add-ServiceUser $connection $AiUser 'Incode MCP: доступ ИИ, только чтение' $aiRoles
            if ($AccessGroup) { Add-AccessGroup $connection $AiUser $aiRoles }
            elseif (Test-RecordLevelAccess $connection) {
                Write-Output 'ВНИМАНИЕ: в базе включены ограничения на уровне записей. Если ИИ получает отказ user_not_configured или данные неполные, повторите команду с ключом -AccessGroup.'
            }
            if ($password) { $values.IMCP_ONEC_USER = $AiUser; $values.IMCP_ONEC_PASSWORD = $password; Save-Settings $values }
            if ($Bot) {
                $password = Add-ServiceUser $connection $BotUser 'Incode MCP: служба Telegram-бота' @($ServiceRole, $BotRole, $SettingsRole)
                if ($password) {
                    $EnvFile = Join-Path $Here 'imcp-bot.env'
                    $values.IMCP_ONEC_USER = $BotUser; $values.IMCP_ONEC_PASSWORD = $password; Save-Settings $values
                }
            }
            Write-Step 'База'
            Write-Output "Конфигурация: $(Get-ComValue $metadata 'Synonym'), $(Get-ComValue $metadata 'Version')"
            $extensions = Invoke-ComMethod (Get-ComValue $connection 'ConfigurationExtensions') 'Get' @()
            for ($i = 0; $i -lt (Invoke-ComMethod $extensions 'Count' @()); $i++) {
                $item = Invoke-ComMethod $extensions 'Get' @($i)
                if ((Get-ComValue $item 'Name') -eq $ExtensionName) {
                    Write-Output "Расширение: $ExtensionName $(Get-ComValue $item 'Version'), активно: $(Get-ComValue $item 'Active'), безопасный режим: $(Get-ComValue $item 'SafeMode')"
                }
            }
            [void][Runtime.InteropServices.Marshal]::ReleaseComObject($connection); $connection = $null
            [GC]::Collect(); [GC]::WaitForPendingFinalizers()
        }
    }
} catch {
    $failed = $true
    $reason = $_.Exception
    while ($reason.InnerException) { $reason = $reason.InnerException }
    Write-Output "ОШИБКА: $($reason.Message)"
} finally { $script:Password = $null }

Write-Output ''
if ($failed) { Write-Output 'Не всё выполнено, см. ошибку выше.'; exit 1 }
if ($Undo) { Write-Output 'Готово. Публикацию на веб-сервере уберите отдельно, см. docs/install.md.' } else { Write-Output 'Готово. Дальше: публикация на веб-сервере, см. docs/install.md, шаг 2.' }
