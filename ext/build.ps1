<#
Сборка и установка расширения IncodeMCP пакетным режимом конфигуратора 1С.

ВНИМАНИЕ. Действия load, update и delete МЕНЯЮТ информационную базу.
Запускать только с разрешения владельца базы. Другие базы сервера не затрагиваются:
в строке подключения указана одна база.

  -Action load     загрузить исходники ext\src в расширение (база данных ещё не обновляется)
  -Action update   применить расширение к базе (/UpdateDBCfg только для этого расширения)
  -Action check    синтаксический контроль модулей расширения (только чтение)
  -Action dump     сохранить расширение в ext\build\IncodeMCP.cfe (только чтение)
  -Action delete   удалить расширение из базы (откат)

Пример:
  $env:ONEC_PWD = '...'
  powershell -NoProfile -ExecutionPolicy Bypass -File ext\build.ps1 -Action load -Server srv -Base base -User admin

Для проверки на пустой файловой базе вместо -Server и -Base указать -File <каталог базы>
(-Action create создаёт такую базу; сервер 1С при этом не участвует).

Пароль берётся из переменной окружения ONEC_PWD и в файлы не записывается.
Журналы конфигуратора: ext\build\logs (в git не попадают).
#>
param(
    [Parameter(Mandatory = $true)][ValidateSet('create', 'load', 'update', 'check', 'dump', 'delete')][string]$Action,
    [string]$Server,
    [string]$Base,
    [string]$User,
    [string]$File,
    [int]$TimeoutSec = 900,
    [string]$Platform = 'C:\Program Files\1cv8\8.3.27.1688\bin\1cv8.exe'
)

$ErrorActionPreference = 'Stop'
$ExtensionName = 'IncodeMCP'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Source = Join-Path $Root 'src'
$BuildDir = Join-Path $Root 'build'
$LogDir = Join-Path $BuildDir 'logs'
$Cfe = Join-Path $BuildDir "$ExtensionName.cfe"

if (-not (Test-Path $Platform)) { throw "Не найдена платформа 1С: $Platform" }
if ($File) {
    if ($Server -or $Base) { throw 'Укажите либо -File, либо -Server и -Base.' }
} elseif (-not ($Server -and $Base -and $User)) {
    throw 'Для серверной базы нужны -Server, -Base и -User.'
}
if ($Action -eq 'create' -and -not $File) { throw 'Действие create только для файловой базы (-File).' }
if (-not (Test-Path (Join-Path $Source 'Configuration.xml'))) { throw "Не найдены исходники расширения: $Source" }
New-Item -ItemType Directory -Force $LogDir | Out-Null

function Read-Log([string]$path) {
    if (-not (Test-Path $path)) { return '' }
    $bytes = [IO.File]::ReadAllBytes($path)
    if ($bytes.Length -eq 0) { return '' }
    $utf8 = New-Object Text.UTF8Encoding($false, $true)
    try { return $utf8.GetString($bytes).TrimStart([char]0xFEFF) }
    catch { return [Text.Encoding]::GetEncoding(1251).GetString($bytes) }
}

function Start-Platform([string]$name, [string[]]$arguments, [string]$log) {
    if (Test-Path $log) { Remove-Item -LiteralPath $log -Force }
    $watch = [Diagnostics.Stopwatch]::StartNew()
    $process = Start-Process -FilePath $Platform -ArgumentList $arguments -PassThru -NoNewWindow
    $null = $process.Handle   # иначе в PowerShell 5.1 не читается код завершения
    if (-not $process.WaitForExit($TimeoutSec * 1000)) {
        # Останавливаем только свой процесс, по его номеру.
        Stop-Process -Id $process.Id -Force
        throw "Шаг $name не завершился за $TimeoutSec с, процесс остановлен"
    }
    $watch.Stop()
    return @{ Code = $process.ExitCode; Seconds = [int]$watch.Elapsed.TotalSeconds }
}

function Invoke-Designer([string]$name, [string[]]$tail) {
    $log = Join-Path $LogDir "$name.log"

    # Каждый аргумент в кавычках: иначе 1С неверно разбирает пути с пробелами и кириллицей.
    if ($File) {
        $connection = @('/F', """$File""")
        if ($User) { $connection += @('/N', """$User""", '/P', """$($env:ONEC_PWD)""") }
    } else {
        $connection = @('/S', """$Server\$Base""", '/N', """$User""", '/P', """$($env:ONEC_PWD)""")
    }
    $arguments = @('DESIGNER') + $connection +
        $tail + @('/Out', """$log""", '/DisableStartupDialogs', '/DisableStartupMessages')

    $run = Start-Platform $name $arguments $log

    Write-Output "== $name : код $($run.Code), $($run.Seconds) с"
    $text = Read-Log $log
    if ([string]::IsNullOrWhiteSpace($text)) { Write-Output '   (сообщений нет)' } else { Write-Output $text.Trim() }
    if ($run.Code -ne 0) { throw "Конфигуратор завершился с кодом $($run.Code), шаг $name" }
}

function New-FileBase {
    if (Test-Path (Join-Path $File '1Cv8.1CD')) { throw "База уже есть: $File" }
    $log = Join-Path $LogDir 'create.log'
    $arguments = @('CREATEINFOBASE', """File='$File'""", '/Out', """$log""", '/DisableStartupDialogs', '/DisableStartupMessages')
    $run = Start-Platform 'create' $arguments $log
    Write-Output "== create : код $($run.Code), $($run.Seconds) с"
    $text = Read-Log $log
    if (-not [string]::IsNullOrWhiteSpace($text)) { Write-Output $text.Trim() }
    if ($run.Code -ne 0) { throw "Не удалось создать файловую базу, код $($run.Code)" }
}

switch ($Action) {
    'create' { New-FileBase }
    'load'   { Invoke-Designer 'load'   @('/LoadConfigFromFiles', """$Source""", '-Extension', $ExtensionName) }
    'update' { Invoke-Designer 'update' @('/UpdateDBCfg', '-Extension', $ExtensionName) }
    'check'  { Invoke-Designer 'check'  @('/CheckModules', '-Server', '-ExtendedModulesCheck', '-Extension', $ExtensionName) }
    'dump'   { Invoke-Designer 'dump'   @('/DumpCfg', """$Cfe""", '-Extension', $ExtensionName); Write-Output "Файл: $Cfe" }
    'delete' { Invoke-Designer 'delete' @('/DeleteCfg', '-Extension', $ExtensionName) }
}
