<#
Бот владельца в Telegram: настройка, запуск, остановка, автозапуск. Описание: docs\telegram-owner.md
Двойной щелчок по telegram.cmd открывает меню. Без меню: telegram.cmd setup | check | start | stop | status | autostart-on | autostart-off
Права администратора нужны только двум последним: Windows спросит сама.
#>
param(
    [ValidateSet('menu', 'setup', 'check', 'start', 'stop', 'status', 'autostart-on', 'autostart-off')]
    [string]$Action = 'menu',
    [string]$EnvFile = '',
    [string]$TaskName = 'Incode MCP Telegram',
    [string]$User = [Security.Principal.WindowsIdentity]::GetCurrent().Name,
    [switch]$Elevated
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root 'proxy\.venv\Scripts\python.exe'
if (-not $EnvFile) { $EnvFile = Join-Path $root '.env.owner' }
$arguments = "-X utf8 -m incode_bot owner --env-file `"$EnvFile`""

function Get-DataFolder {
    $folder = 'logs/owner'
    if (Test-Path $EnvFile) {
        $line = Get-Content $EnvFile -Encoding UTF8 | Where-Object { $_ -match '^\s*IMCP_OWNER_DIR\s*=\s*(.+)$' } | Select-Object -First 1
        if ($line) { $folder = ($line -split '=', 2)[1].Trim() }
    }
    if ([IO.Path]::IsPathRooted($folder)) { return $folder }
    return Join-Path (Split-Path -Parent $EnvFile) $folder
}

function Invoke-Bot([string]$Mode) {
    # Не через конвейер: иначе русский текст испортится, а вопросы настройки не появятся на экране.
    $line = "-X utf8 -m incode_bot $Mode --env-file `"$EnvFile`""
    $process = Start-Process $python -ArgumentList $line -WorkingDirectory (Join-Path $root 'bot') -NoNewWindow -Wait -PassThru
    return $process.ExitCode
}

function Test-Configured {
    if (Test-Path $EnvFile) { return $true }
    Write-Host 'Бот ещё не настроен. Сначала пункт 1.' -ForegroundColor Yellow
    return $false
}

function Test-Running {
    # Файл замка занят, пока бот работает: Windows снимает замок сама, даже после сбоя.
    $lock = Join-Path (Get-DataFolder) 'bot.lock'
    if (-not (Test-Path $lock)) { return $false }
    $stream = [IO.File]::Open($lock, 'Open', 'ReadWrite', 'ReadWrite')
    try { $stream.Lock(0, 1); $stream.Unlock(0, 1); return $false } catch [IO.IOException] { return $true } finally { $stream.Close() }
}

function Wait-Running([bool]$Wanted, [int]$Seconds) {
    $until = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $until) {
        if ((Test-Running) -eq $Wanted) { return $true }
        Start-Sleep -Milliseconds 300
    }
    return $false
}

function Start-Bot {
    if (-not (Test-Configured)) { return }
    $stop = Join-Path (Get-DataFolder) 'stop'
    if (Test-Path $stop) { Remove-Item $stop }
    if (Test-Running) { Write-Host 'Бот уже работает.' -ForegroundColor Green; return }
    $viaTask = $false
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        try { Start-ScheduledTask -TaskName $TaskName; $viaTask = $true } catch { }
    }
    if (-not $viaTask) { Start-Process $python -ArgumentList $arguments -WorkingDirectory (Join-Path $root 'bot') -WindowStyle Hidden }
    if ((Wait-Running $true 20) -and -not (Wait-Running $false 3)) { Write-Host 'Бот запущен. Это окно можно закрыть.' -ForegroundColor Green }
    else {
        Write-Host 'Бот не запустился. Последние строки его журнала:' -ForegroundColor Red
        $log = Join-Path (Get-DataFolder) 'bot.log'
        if (Test-Path $log) { Get-Content $log -Encoding UTF8 -Tail 5 } else { Write-Host 'Журнала нет. Выполните пункт 5, проверку.' }
    }
}

function Stop-Bot {
    if (-not (Test-Configured)) { return }
    $folder = Get-DataFolder
    New-Item -ItemType Directory -Force $folder | Out-Null
    Set-Content (Join-Path $folder 'stop') 'Остановлен владельцем. Файл удаляет пункт 2, «Запустить».' -Encoding UTF8
    if (Wait-Running $false 20) { Write-Host 'Бот остановлен. Сам он не запустится, даже после перезагрузки, пока вы не нажмёте «Запустить».' -ForegroundColor Green }
    else { Write-Host 'Бот не остановился за 20 секунд. Повторите.' -ForegroundColor Red }
}

function Show-Status {
    if (-not (Test-Configured)) { return }
    Invoke-Bot 'owner-status' | Out-Null
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($task) { Write-Host "Автозапуск включён ($($task.State))." } else { Write-Host 'Автозапуск выключен или виден только администратору.' }
}

function Invoke-Elevated([string]$Name) {
    # Имя пользователя передаём: в окне администратора может быть другая учётная запись.
    $line = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Action $Name -EnvFile `"$EnvFile`" -TaskName `"$TaskName`" -User `"$User`" -Elevated"
    try { Start-Process powershell -Verb RunAs -ArgumentList $line -Wait } catch { Write-Host 'Windows не дала права администратора. Ничего не изменено.' -ForegroundColor Yellow }
}

function New-BotTask {
    $action = New-ScheduledTaskAction -Execute $python -Argument $arguments -WorkingDirectory (Join-Path $root 'bot')
    # Два повода для запуска: включение компьютера и проверка каждые 5 минут. Если бот работает, второй экземпляр не появится.
    $triggers = @(
        (New-ScheduledTaskTrigger -AtStartup),
        (New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5))
    )
    # S4U: работает до входа в Windows, пароль нигде не сохраняется. Права обычные, не администратора.
    $principal = New-ScheduledTaskPrincipal -UserId $User -LogonType S4U -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
    return New-ScheduledTask -Action $action -Trigger $triggers -Principal $principal -Settings $settings -Description 'Telegram-бот владельца Incode MCP для 1С. Включает и выключает tools\telegram.cmd'
}

function Enable-Autostart {
    if (-not (Test-Configured)) { return }
    if (-not $Elevated) { Invoke-Elevated 'autostart-on'; Show-Status; return }
    Register-ScheduledTask -TaskName $TaskName -InputObject (New-BotTask) -Force | Out-Null
    # Владельцу: видеть и запускать задачу без прав администратора. Менять её может только администратор.
    $sid = (New-Object Security.Principal.NTAccount($User)).Translate([Security.Principal.SecurityIdentifier]).Value
    $service = New-Object -ComObject Schedule.Service
    $service.Connect()
    $service.GetFolder('\').GetTask($TaskName).SetSecurityDescriptor("D:(A;;FA;;;BA)(A;;FA;;;SY)(A;;GRGX;;;$sid)", 0)
    Write-Host 'Автозапуск включён: бот стартует при включении компьютера, до входа в Windows.' -ForegroundColor Green
}

function Disable-Autostart {
    if (-not $Elevated) { Invoke-Elevated 'autostart-off'; Show-Status; return }
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) { Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false }
    Write-Host 'Автозапуск выключен. Работающий бот останавливает пункт 3.' -ForegroundColor Green
}

function Invoke-Action([string]$Name) {
    switch ($Name) {
        'setup' { if ((Invoke-Bot 'owner-setup') -eq 0) { Invoke-Bot 'owner-check' | Out-Null } }
        'check' { if (Test-Configured) { Invoke-Bot 'owner-check' | Out-Null } }
        'start' { Start-Bot }
        'stop' { Stop-Bot }
        'status' { Show-Status }
        'autostart-on' { Enable-Autostart }
        'autostart-off' { Disable-Autostart }
    }
}

if (-not (Test-Path $python)) { Write-Host "Не найден Python проекта: $python" -ForegroundColor Red; exit 1 }
if ($Action -ne 'menu') {
    try { Invoke-Action $Action } catch { Write-Host "Ошибка: $($_.Exception.Message)" -ForegroundColor Red; if ($Elevated) { Read-Host 'Нажмите Enter' }; exit 1 }
    exit 0
}
$items = [ordered]@{ '1' = 'setup'; '2' = 'start'; '3' = 'stop'; '4' = 'status'; '5' = 'check'; '6' = 'autostart-on'; '7' = 'autostart-off' }
while ($true) {
    Write-Host "`nБот владельца в Telegram`n"
    Write-Host '  1  Настроить: токен и ваш номер'
    Write-Host '  2  Запустить'
    Write-Host '  3  Остановить'
    Write-Host '  4  Состояние'
    Write-Host '  5  Проверить связь: Claude, Telegram, базы'
    Write-Host '  6  Включить автозапуск'
    Write-Host '  7  Выключить автозапуск'
    Write-Host '  0  Выход'
    $choice = (Read-Host "`nНомер").Trim()
    if ($choice -eq '0') { break }
    if (-not $items.Contains($choice)) { continue }
    try { Invoke-Action $items[$choice] } catch { Write-Host "Ошибка: $($_.Exception.Message)" -ForegroundColor Red }
}
