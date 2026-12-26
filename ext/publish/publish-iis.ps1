<#
Публикация сервиса Incode MCP в IIS. Запускать от имени администратора на компьютере с IIS.

    powershell -NoProfile -ExecutionPolicy Bypass -File publish-iis.ps1 -Server 1c-server -Base buh

Создаёт отдельный сайт IncodeMCP: свой пул, свой порт, HTTPS. Другие сайты, пулы и публикации не меняет.
Наружу отдаётся только сервис imcp_API: клиенты 1С, OData и веб-сервисы через этот адрес закрыты.

Прокси на этом же компьютере: ключи -Address и -DnsName не нужны, адрес будет https://127.0.0.1:8443/imcp.
Прокси на другом компьютере: -Address внутренний IP этого сервера, -DnsName имя, по которому к нему обращается прокси.
Свой сертификат из хранилища компьютера: -Thumbprint. Без него создаётся самоподписанный, его открытая часть
ложится в файл imcp-cert.pem: скопируйте файл к прокси и укажите в IMCP_ONEC_CA_FILE.

Файл публикации строится по default.vrd.example, лежащему рядом. Откат: та же команда с ключом -Undo.
#>
param(
    [string]$Server,
    [string]$Base,
    [string]$Address = '127.0.0.1',
    [string]$DnsName = 'localhost',
    [int]$Port = 8443,
    [string]$Thumbprint,
    [string]$Version = '8.3.*',
    [string]$Folder = 'C:\IncodeMCP\iis',
    [switch]$Undo
)

$ErrorActionPreference = 'Stop'
$Name = 'IncodeMCP'
$CertName = 'Incode MCP'
$AppId = '{2a5f2c1e-7f0b-4a55-9d3c-6c1f0f7f9b42}'
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$SiteDir = Join-Path $Folder 'site'
$AppDir = Join-Path $Folder 'imcp'
$State = Join-Path $Folder 'state.json'
$AppHost = 'MACHINE/WEBROOT/APPHOST'
$Restriction = 'system.webServer/security/isapiCgiRestriction'
$Location = "$Name/imcp"

$me = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Запустите PowerShell от имени администратора' }
try { Import-Module WebAdministration } catch { throw 'Не установлен IIS с консолью управления, см. docs/install.md, шаг 2' }

function Remove-Publication {
    if (Test-Path "IIS:\Sites\$Name") { Remove-Website -Name $Name; Write-Output "Сайт $Name удалён" }
    if (Get-WebConfigurationLocation -Name $Location -PSPath $AppHost -ErrorAction SilentlyContinue) {
        Remove-WebConfigurationLocation -Name $Location -PSPath $AppHost
    }
    if (Test-Path "IIS:\AppPools\$Name") { Remove-WebAppPool -Name $Name; Write-Output "Пул $Name удалён" }
    if (-not (Test-Path $State)) { return }
    # Убираем только то, что добавил этот скрипт.
    $saved = Get-Content $State -Raw | ConvertFrom-Json
    if (netsh http show sslcert ipport=$($saved.endpoint) | Select-String -SimpleMatch $AppId) {
        netsh http delete sslcert ipport=$($saved.endpoint) | Out-Null
    }
    if ($saved.ownCertificate) {
        Get-ChildItem Cert:\LocalMachine\My | Where-Object { $_.FriendlyName -eq $CertName } | ForEach-Object { Remove-Item -LiteralPath $_.PSPath -DeleteKey }
    }
    if ($saved.moduleAllowed) { Clear-WebConfiguration -PSPath $AppHost -Filter "$Restriction/add[@path='$($saved.module)']" }
    Remove-Item -LiteralPath $State -Force
    Write-Output 'Сертификат и разрешение модуля 1С убраны'
}

if ($Undo) { Remove-Publication; Write-Output 'Готово.'; exit 0 }

# --- проверки до начала ---
if (-not $Server -or -not $Base) { throw 'Укажите -Server и -Base' }
$template = Join-Path $Here 'default.vrd.example'
if (-not (Test-Path $template)) { throw 'Рядом со скриптом нет файла default.vrd.example' }
$Dll = Get-ChildItem "$env:ProgramFiles\1cv8\$Version\bin\wsisapi.dll" -ErrorAction SilentlyContinue |
    Sort-Object { [version]$_.Directory.Parent.Name } | Select-Object -Last 1 -ExpandProperty FullName
if (-not $Dll) { throw "Нет модуля wsisapi.dll для платформы $Version. В установке 1С добавьте «Модули расширения веб-сервера»" }
if (-not (Get-WebGlobalModule -Name 'IsapiModule')) { throw 'В IIS не включены «Расширения ISAPI», см. docs/install.md, шаг 2' }

New-Item -ItemType Directory -Force $SiteDir, $AppDir | Out-Null
Remove-Publication
if (Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue) { throw "Порт $Port уже занят другой программой, укажите другой: -Port" }

# --- файл публикации ---
$escape = { param($text) [Security.SecurityElement]::Escape($text) }
$vrd = [IO.File]::ReadAllText($template).Replace('СЕРВЕР&quot;;Ref=&quot;БАЗА', "$(& $escape $Server)&quot;;Ref=&quot;$(& $escape $Base)")
[IO.File]::WriteAllText((Join-Path $AppDir 'default.vrd'), $vrd, (New-Object Text.UTF8Encoding($true)))

# Что сделано, записываем сразу: тогда -Undo уберёт всё и после ошибки на середине.
$saved = @{ endpoint = "${Address}:$Port"; ownCertificate = -not $Thumbprint; module = $Dll; moduleAllowed = $false }
$saved | ConvertTo-Json | Out-File $State -Encoding ascii

# --- пул ---
New-WebAppPool -Name $Name | Out-Null
Set-ItemProperty "IIS:\AppPools\$Name" -Name managedRuntimeVersion -Value ''
Set-ItemProperty "IIS:\AppPools\$Name" -Name enable32BitAppOnWin64 -Value $false
& icacls.exe $Folder /grant "IIS AppPool\${Name}:(OI)(CI)RX" /Q | Out-Null

# --- сертификат ---
if ($Thumbprint) { $cert = Get-Item "Cert:\LocalMachine\My\$Thumbprint" } else {
    $names = "DNS=$DnsName&IPAddress=$Address"
    $cert = New-SelfSignedCertificate -Subject "CN=$DnsName" -TextExtension @("2.5.29.17={text}$names") -CertStoreLocation Cert:\LocalMachine\My `
        -FriendlyName $CertName -KeyAlgorithm RSA -KeyLength 2048 -HashAlgorithm SHA256 -KeyExportPolicy NonExportable -NotAfter (Get-Date).AddYears(2)
    $pem = "-----BEGIN CERTIFICATE-----`n" + [Convert]::ToBase64String($cert.RawData, 'InsertLineBreaks').Replace("`r", '') + "`n-----END CERTIFICATE-----`n"
    [IO.File]::WriteAllText((Join-Path $Folder 'imcp-cert.pem'), $pem)
    Write-Output "Сертификат создан, действует до $($cert.NotAfter.ToString('dd.MM.yyyy')): $Folder\imcp-cert.pem"
}

# --- сайт ---
New-Item "IIS:\Sites\$Name" -Bindings @{ protocol = 'https'; bindingInformation = "${Address}:${Port}:" } -PhysicalPath $SiteDir | Out-Null
Set-ItemProperty "IIS:\Sites\$Name" -Name applicationPool -Value $Name
New-WebApplication -Site $Name -Name 'imcp' -PhysicalPath $AppDir -ApplicationPool $Name | Out-Null
$answer = netsh http add sslcert ipport=$($saved.endpoint) certhash=$($cert.Thumbprint) appid=$AppId certstorename=MY
if ($LASTEXITCODE -ne 0) { throw "Сертификат не привязан: $($answer -join ' ')" }

if (-not (Get-WebConfigurationProperty -PSPath $AppHost -Filter "$Restriction/add[@path='$Dll']" -Name 'path' -ErrorAction SilentlyContinue)) {
    Add-WebConfiguration -PSPath $AppHost -Filter $Restriction -Value @{ path = $Dll; allowed = $true; description = 'Incode MCP: 1C' }
    $saved.moduleAllowed = $true
}
$saved | ConvertTo-Json | Out-File $State -Encoding ascii

Add-WebConfiguration -PSPath $AppHost -Location $Location -Filter 'system.webServer/handlers' -AtIndex 0 -Value @{
    name = '1C Web-service Extension'; path = '*'; verb = '*'; modules = 'IsapiModule'
    scriptProcessor = $Dll; resourceType = 'Unspecified'; requireAccess = 'None'
}
# Иначе IIS подменяет ответы 1С с кодами 4xx своими страницами.
Set-WebConfigurationProperty -PSPath $AppHost -Location $Location -Filter 'system.webServer/httpErrors' -Name existingResponse -Value 'PassThrough'

Start-Website -Name $Name -ErrorAction SilentlyContinue
Start-Sleep -Seconds 2
$url = "https://${Address}:$Port/imcp"
$code = & curl.exe -s -k -o NUL -m 40 -w '%{http_code}' "$url/hs/imcp/v1/ping"
Write-Output "Адрес для прокси: $url/hs/imcp"
Write-Output "Ответ без пароля: $code, должно быть 401"
if ($code -ne '401') { exit 1 }
Write-Output 'Готово.'
