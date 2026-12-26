<#
Установка Incode MCP в одну базу 1С. Запускать на сервере 1С.

    powershell -NoProfile -ExecutionPolicy Bypass -File install.ps1 -Base Akbar_osh

Что делает, только в указанной базе:
  1. Ставит расширение IncodeMCP из файла IncodeMCP.cfe, лежащего рядом.
  2. Создаёт пользователей imcp_test (роль imcp_ИспользованиеСервиса) и imcp_norole (без ролей).
     Пароли берёт из файла users.env рядом и после создания удаляет этот файл.
  3. Проверяет ответ сервиса через http://localhost, если указан -LocalUrl.

IIS, nginx, другие базы и типовую конфигурацию не меняет.
Откат: та же команда с -Undo (удаляет расширение и этих двух пользователей).

Конфигуратор этой базы должен быть закрыт. Пароль администратора 1С спрашивается на экране
и никуда не записывается.
#>
param(
    [string]$Server = 'localhost',
    [string]$Base,
    [string]$User = 'Администратор',
    [string]$File,
    [string]$LocalUrl,
    [switch]$Undo,
    [int]$TimeoutSec = 600
)

$ErrorActionPreference = 'Stop'
$ExtensionName = 'IncodeMCP'
$ServiceRole = 'imcp_ИспользованиеСервиса'
$TestUser = 'imcp_test'
$NoRoleUser = 'imcp_norole'
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Cfe = Join-Path $Here "$ExtensionName.cfe"
$UsersFile = Join-Path $Here 'users.env'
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
    $log = Join-Path $env:TEMP 'imcp_install.log'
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
    if ($text) { Write-Output "   $text" }
}

function Connect-Base {
    if ($File) { $target = "File=""$File"";" } else { $target = "Srvr=""$Server"";Ref=""$Base"";" }
    $quoted = $script:Password.Replace('"', '""')
    $connector = New-Object -ComObject 'V83.COMConnector'
    return $connector.Connect($target + "Usr=""$User"";Pwd=""$quoted"";")
}

function Set-StandUser($connection, [string]$name, [string]$password, [string]$role) {
    $users = Get-ComValue $connection 'InfoBaseUsers'
    $account = Invoke-ComMethod $users 'FindByName' @($name)
    $result = 'создан'
    # Прежний тестовый пользователь удаляется целиком: так у него не останется лишних ролей.
    if ($null -ne $account) { [void](Invoke-ComMethod $account 'Delete' @()); $result = 'пересоздан' }
    $account = Invoke-ComMethod $users 'CreateUser' @()
    Set-ComValue $account 'Name' $name
    Set-ComValue $account 'FullName' 'Incode MCP: тестовый пользователь стенда'
    Set-ComValue $account 'StandardAuthentication' $true
    Set-ComValue $account 'OSAuthentication' $false
    Set-ComValue $account 'ShowInList' $false
    Set-ComValue $account 'Password' $password
    $roles = Get-ComValue $account 'Roles'
    if ($role) {
        $metadataRoles = Get-ComValue (Get-ComValue $connection 'Metadata') 'Roles'
        $found = Invoke-ComMethod $metadataRoles 'Find' @($role)
        if ($null -eq $found) { throw "В базе нет роли $role" }
        [void](Invoke-ComMethod $roles 'Add' @($found))
    }
    [void](Invoke-ComMethod $account 'Write' @())
    Write-Output "$name : $result"
}

function Remove-StandUser($connection, [string]$name) {
    $account = Invoke-ComMethod (Get-ComValue $connection 'InfoBaseUsers') 'FindByName' @($name)
    if ($null -eq $account) { Write-Output "$name : не найден"; return }
    [void](Invoke-ComMethod $account 'Delete' @())
    Write-Output "$name : удалён"
}

function Test-LocalService([string]$title, [string]$name, [string]$password) {
    # Только localhost: пароль не выходит за пределы этого компьютера.
    $token = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes("${name}:$password"))
    $request = [Net.WebRequest]::Create($LocalUrl.TrimEnd('/') + '/v1/ping')
    $request.Proxy = $null; $request.Timeout = 30000; $request.AllowAutoRedirect = $false
    $request.Headers['Authorization'] = "Basic $token"
    $response = $null
    try { $response = $request.GetResponse() } catch [Net.WebException] {
        $response = $_.Exception.Response
        if ($null -eq $response) { Write-Output "$title : нет ответа, $($_.Exception.Message)"; return }
    }
    $reader = New-Object IO.StreamReader($response.GetResponseStream(), [Text.Encoding]::UTF8)
    $body = ($reader.ReadToEnd() -replace '<[^>]+>', ' ' -replace '\s+', ' ').Trim()
    $reader.Close()
    if ($body.Length -gt 250) { $body = $body.Substring(0, 250) }
    Write-Output "$title : код $([int]$response.StatusCode), $body"
    $response.Close()
}

# --- проверки до начала ---
if (-not $File -and -not $Base) { throw 'Укажите базу: -Base ИмяБазы' }
if ($LocalUrl -and $LocalUrl -notmatch '^https?://(localhost|127\.0\.0\.1)(:\d+)?/') { throw '-LocalUrl может вести только на localhost' }
if (-not $Undo -and -not (Test-Path $Cfe)) { throw "Рядом со скриптом нет файла $ExtensionName.cfe" }
$Platform = Get-ChildItem "$env:ProgramFiles\1cv8\8.3.*\bin\1cv8.exe" |
    Sort-Object { [version]$_.Directory.Parent.Name } | Select-Object -Last 1 -ExpandProperty FullName
if (-not $Platform) { throw 'Не найдена платформа 1С' }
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
            Remove-StandUser $connection $TestUser
            Remove-StandUser $connection $NoRoleUser
            [void][Runtime.InteropServices.Marshal]::ReleaseComObject($connection); $connection = $null
            [GC]::Collect(); [GC]::WaitForPendingFinalizers()
        } else { Write-Output "Пользователей $TestUser и $NoRoleUser удалите в конфигураторе" }
        Invoke-Designer 'Удаление расширения' @('/DeleteCfg', '-Extension', $ExtensionName)
    } else {
        Write-Step 'Расширение'
        Invoke-Designer 'Загрузка' @('/LoadCfg', """$Cfe""", '-Extension', $ExtensionName)
        Invoke-Designer 'Применение к базе' @('/UpdateDBCfg', '-Extension', $ExtensionName)
        Invoke-Designer 'Проверка модулей' @('/CheckModules', '-Server', '-ExtendedModulesCheck', '-Extension', $ExtensionName)

        Write-Step 'Пользователи'
        $passwords = @{}
        if (Test-Path $UsersFile) {
            Get-Content $UsersFile | Where-Object { $_ -match '^(\w+)=(.+)$' } | ForEach-Object { $passwords[$Matches[1]] = $Matches[2] }
        }
        if (-not $comReady) {
            Write-Output 'COM-соединитель 1С на этом компьютере не зарегистрирован, пользователи не созданы.'
        } elseif (-not ($passwords['IMCP_IT_PASSWORD'] -and $passwords['IMCP_IT_NOROLE_PASSWORD'])) {
            Write-Output 'Рядом нет файла users.env с паролями, пользователи не созданы.'
        } else {
            $connection = Connect-Base
            $metadata = Get-ComValue $connection 'Metadata'
            Set-StandUser $connection $TestUser $passwords['IMCP_IT_PASSWORD'] $ServiceRole
            Set-StandUser $connection $NoRoleUser $passwords['IMCP_IT_NOROLE_PASSWORD'] ''
            Remove-Item -LiteralPath $UsersFile -Force
            Write-Output 'Файл users.env с паролями удалён с этого компьютера'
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
        if ($LocalUrl -and $passwords['IMCP_IT_PASSWORD']) {
            Write-Step 'Ответ сервиса через localhost'
            Test-LocalService 'с ролью' $TestUser $passwords['IMCP_IT_PASSWORD']
            Test-LocalService 'без роли' $NoRoleUser $passwords['IMCP_IT_NOROLE_PASSWORD']
            Test-LocalService 'неверный пароль' $TestUser 'wrong-password'
        }
    }
} catch {
    $failed = $true
    $reason = $_.Exception
    while ($reason.InnerException) { $reason = $reason.InnerException }
    Write-Output "ОШИБКА: $($reason.Message)"
} finally { $script:Password = $null }

Write-Step 'Адреса этого компьютера'
Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.IPAddress -notmatch '^(127|169\.254)\.' } |
    ForEach-Object { "$($_.InterfaceAlias): $($_.IPAddress)" }

Write-Output ''
if ($failed) { Write-Output 'Не всё выполнено. Пришлите этот вывод.'; exit 1 }
Write-Output 'Готово. Пришлите этот вывод.'
