<#
Проверка веб-сервера на сервере 1С. ТОЛЬКО ЧТЕНИЕ.
Ничего не устанавливает, не меняет и не записывает файлов: результат только на экране.

Запуск на самом сервере (лучше от имени администратора):
    powershell -NoProfile -ExecutionPolicy Bypass -File check-webserver.ps1 -Base ИмяБазы

Содержимое default.vrd и имена других баз не выводятся (в vrd могут быть пароли):
только число публикаций и признаки.
#>
param([Parameter(Mandatory = $true)][string]$Base)

$ErrorActionPreference = 'SilentlyContinue'
function Section($title) { ''; "=== $title ===" }

Section 'Компьютер'
"Имя: $env:COMPUTERNAME"
'ОС: ' + (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion').ProductName
$principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
'Запущено от администратора: ' + $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

Section 'Службы веб-серверов'
$services = Get-Service | Where-Object { $_.Name -match '^(W3SVC|WAS)$' -or $_.Name -match 'Apache|nginx' -or $_.DisplayName -match 'Apache|nginx' }
if ($services) {
    foreach ($s in $services) {
        $image = (Get-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Services\$($s.Name)").ImagePath
        '{0} | {1} | {2} | запуск: {3} | {4}' -f $s.Name, $s.DisplayName, $s.Status, $s.StartType, $image
    }
} else { 'Служб IIS, Apache и nginx не найдено' }

Section 'Компоненты IIS'
if (Get-Command Get-WindowsFeature) {
    Get-WindowsFeature Web-Server, Web-ISAPI-Ext, Web-ISAPI-Filter, Web-Basic-Auth, Web-Windows-Auth, Web-Mgmt-Console |
        ForEach-Object { '{0}: {1}' -f $_.Name, $_.InstallState }
} else { 'Get-WindowsFeature недоступен (не серверная ОС)' }

Section 'Кто слушает порты 80, 443, 8080, 8443'
$listen = Get-NetTCPConnection -State Listen | Where-Object { $_.LocalPort -in 80, 443, 8080, 8443 }
if ($listen) {
    $listen | ForEach-Object {
        $proc = Get-Process -Id $_.OwningProcess
        '{0}:{1} | PID {2} | {3}' -f $_.LocalAddress, $_.LocalPort, $_.OwningProcess, $proc.ProcessName
    } | Sort-Object -Unique
} else { 'Эти порты никто не слушает' }

Section 'Сайты, приложения и пулы IIS'
$appcmd = "$env:windir\System32\inetsrv\appcmd.exe"
if (Test-Path $appcmd) {
    $sites = & $appcmd list site
    if ($LASTEXITCODE -eq 0) {
        'Сайты:'; $sites
        'Пулы:'; & $appcmd list apppool
        'Число приложений: ' + @(& $appcmd list app).Count
    } else { 'IIS установлен, но список сайтов не читается: запустите скрипт от имени администратора' }
} else { 'IIS не установлен (appcmd.exe нет)' }

Section 'Привязки HTTPS (http.sys)'
$ssl = netsh http show sslcert | Select-String ':\d{2,5}\s*$'
if ($ssl) { $ssl | ForEach-Object { $_.Line.Trim() } } else { 'Привязок сертификатов нет' }

Section 'Платформа 1С и модули расширения веб-сервера'
$anyPlatform = $false
foreach ($root in @("$env:ProgramFiles\1cv8", "${env:ProgramFiles(x86)}\1cv8")) {
    Get-ChildItem $root -Directory | Where-Object { $_.Name -match '^\d+\.\d+\.\d+\.\d+$' } | ForEach-Object {
        $anyPlatform = $true
        $bin = Join-Path $_.FullName 'bin'
        $found = @('wsisapi.dll', 'wsap24.dll', 'wsap22.dll', 'webinst.exe') | Where-Object { Test-Path (Join-Path $bin $_) }
        if ($found) { '{0}: {1}' -f $_.FullName, ($found -join ', ') } else { '{0}: модулей веб-расширения нет' -f $_.FullName }
    }
}
if (-not $anyPlatform) { 'Каталоги платформы 1С не найдены' }

Section 'Apache: подключён ли модуль 1С'
$confs = Get-ChildItem 'C:\Apache*\conf\httpd.conf', 'C:\Program Files\Apache*\*\conf\httpd.conf', 'C:\Program Files\Apache*\conf\httpd.conf', 'C:\Program Files (x86)\Apache*\*\conf\httpd.conf', 'C:\xampp\apache\conf\httpd.conf'
if ($confs) {
    foreach ($c in $confs) {
        $c.FullName
        Select-String -Path $c.FullName -Pattern '^\s*LoadModule\s+_1cws_module' | ForEach-Object { '  ' + $_.Line.Trim() }
        '  строк публикаций 1С (ManagedApplicationDescriptor): ' + @(Select-String -Path $c.FullName -Pattern 'ManagedApplicationDescriptor').Count
    }
} else { 'httpd.conf не найден' }

Section 'Публикации 1С (default.vrd), без содержимого'
$roots = @('C:\inetpub\wwwroot') + @(Get-ChildItem 'C:\Apache*\htdocs', 'C:\Program Files\Apache*\*\htdocs', 'C:\Program Files\Apache*\htdocs', 'C:\xampp\htdocs' -Directory | ForEach-Object { $_.FullName })
$vrds = @(Get-ChildItem $roots -Recurse -Depth 3 -Filter 'default.vrd' -File)
"Найдено файлов default.vrd: $($vrds.Count)"
$withPwd = 0; $withHttp = 0; $forBase = 0
foreach ($f in $vrds) {
    $text = Get-Content $f.FullName -Raw
    if ($text -match 'Pwd=') { $withPwd++ }
    if ($text -match '<httpServices') { $withHttp++ }
    if ($text -match ('Ref=(&quot;|")?' + [regex]::Escape($Base) + '(&quot;|"|;)')) { $forBase++ }
}
"Из них с паролем в строке подключения: $withPwd"
"Из них с разделом httpServices: $withHttp"
"Из них для базы ${Base}: $forBase"

''
'Готово. Скопируйте весь вывод и пришлите его.'
