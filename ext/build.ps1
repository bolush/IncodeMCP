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

Пароль берётся из переменной окружения ONEC_PWD и в файлы не записывается.
Журналы конфигуратора: ext\build\logs (в git не попадают).
#>
param(
    [Parameter(Mandatory = $true)][ValidateSet('load', 'update', 'check', 'dump', 'delete')][string]$Action,
    [Parameter(Mandatory = $true)][string]$Server,
    [Parameter(Mandatory = $true)][string]$Base,
    [Parameter(Mandatory = $true)][string]$User,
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

function Invoke-Designer([string]$name, [string[]]$tail) {
    $log = Join-Path $LogDir "$name.log"
    if (Test-Path $log) { Remove-Item -LiteralPath $log -Force }

    # Каждый аргумент в кавычках: иначе 1С неверно разбирает пути с пробелами и кириллицей.
    $arguments = @('DESIGNER', '/S', """$Server\$Base""", '/N', """$User""", '/P', """$($env:ONEC_PWD)""") +
        $tail + @('/Out', """$log""", '/DisableStartupDialogs', '/DisableStartupMessages')

    $watch = [Diagnostics.Stopwatch]::StartNew()
    $process = Start-Process -FilePath $Platform -ArgumentList $arguments -Wait -PassThru -NoNewWindow
    $watch.Stop()

    Write-Output "== $name : код $($process.ExitCode), $([int]$watch.Elapsed.TotalSeconds) с"
    $text = Read-Log $log
    if ([string]::IsNullOrWhiteSpace($text)) { Write-Output '   (сообщений нет)' } else { Write-Output $text.Trim() }
    if ($process.ExitCode -ne 0) { throw "Конфигуратор завершился с кодом $($process.ExitCode), шаг $name" }
}

switch ($Action) {
    'load'   { Invoke-Designer 'load'   @('/LoadConfigFromFiles', """$Source""", '-Extension', $ExtensionName) }
    'update' { Invoke-Designer 'update' @('/UpdateDBCfg', '-Extension', $ExtensionName) }
    'check'  { Invoke-Designer 'check'  @('/CheckModules', '-Server', '-ExtendedModulesCheck', '-Extension', $ExtensionName) }
    'dump'   { Invoke-Designer 'dump'   @('/DumpCfg', """$Cfe""", '-Extension', $ExtensionName); Write-Output "Файл: $Cfe" }
    'delete' { Invoke-Designer 'delete' @('/DeleteCfg', '-Extension', $ExtensionName) }
}
