<#
Стенд разработки: HTTPS-публикация сервиса imcp_API в IIS ЭТОГО компьютера. Нужны права администратора.

Проще всего запустить tools\stand_iis.cmd двойным щелчком. Откат: tools\stand_iis_undo.cmd.

Создаёт отдельный сайт IncodeMCP со своим пулом и сертификатом. Адрес https://127.0.0.1:8443/imcp:
по имени localhost Windows сначала идёт на ::1, где сертификата нет. С других адресов соединение
обрывается до запроса, потому что сертификат привязан только к 127.0.0.1. Другие сайты, пулы и публикации не меняет.
Результат пишет в stand\iis\result.txt. Паролей в скрипте и публикации нет.
#>
param(
    [string]$Server = '1cSrv03',
    [string]$Base = 'TEST_NUR',
    [int]$Port = 8443,
    [string]$PlatformVersion = '8.3.27.1688',
    [switch]$Undo
)

$ErrorActionPreference = 'Stop'
$Name = 'IncodeMCP'
$CertName = 'IncodeMCP stand (localhost)'
$AppId = '{6f0b7c0e-5a52-4f0b-9f0e-2a0d4a1e7c11}'
$Repo = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Dir = Join-Path $Repo 'stand\iis'
$SiteDir = Join-Path $Dir 'site'
$AppDir = Join-Path $Dir 'imcp'
$State = Join-Path $Dir 'state.json'
$Result = Join-Path $Dir 'result.txt'
$Dll = "$env:ProgramFiles\1cv8\$PlatformVersion\bin\wsisapi.dll"
$AppHost = 'MACHINE/WEBROOT/APPHOST'
$Restriction = 'system.webServer/security/isapiCgiRestriction'
$Location = "$Name/imcp"

New-Item -ItemType Directory -Force $SiteDir, $AppDir | Out-Null
$lines = New-Object Collections.ArrayList
function Write-Line([string]$text) { [void]$lines.Add($text); Write-Host $text }
function Save-Result { [IO.File]::WriteAllLines($Result, [string[]]$lines, (New-Object Text.UTF8Encoding($true))) }

function Remove-Stand {
    if (Test-Path "IIS:\Sites\$Name") { Remove-Website -Name $Name; Write-Line "Сайт $Name удалён" }
    if (Get-WebConfigurationLocation -Name $Location -PSPath $AppHost -ErrorAction SilentlyContinue) {
        Remove-WebConfigurationLocation -Name $Location -PSPath $AppHost
    }
    if (Test-Path "IIS:\AppPools\$Name") { Remove-WebAppPool -Name $Name; Write-Line "Пул $Name удалён" }
    if (netsh http show sslcert ipport=127.0.0.1:$Port | Select-String -SimpleMatch $AppId) {
        netsh http delete sslcert ipport=127.0.0.1:$Port | Out-Null
        Write-Line 'Привязка сертификата удалена'
    }
    Get-ChildItem Cert:\LocalMachine\My | Where-Object { $_.FriendlyName -eq $CertName } | ForEach-Object {
        Remove-Item -LiteralPath $_.PSPath -DeleteKey; Write-Line 'Сертификат удалён'
    }
    # Разрешение для модуля 1С убираем, только если его добавил этот скрипт.
    if ((Test-Path $State) -and (Get-Content $State -Raw | ConvertFrom-Json).restrictionAdded) {
        Clear-WebConfiguration -PSPath $AppHost -Filter "$Restriction/add[@path='$Dll']"
        Write-Line 'Разрешение модуля 1С в IIS удалено'
    }
    if (Test-Path $State) { Remove-Item -LiteralPath $State -Force }
}

try {
    $principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Нужен запуск от имени администратора' }
    if (-not (Test-Path $Dll)) { throw "Не найден модуль 1С: $Dll" }
    Import-Module WebAdministration
    [void](Get-ChildItem IIS:\Sites)

    if ($Undo) { Remove-Stand; Write-Line 'Готово: стенд убран.'; return }

    Remove-Stand   # повторный запуск начинает с чистого места
    if (Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue) { throw "Порт $Port уже занят другой программой" }

    $vrd = @"
<?xml version="1.0" encoding="UTF-8"?>
<point xmlns="http://v8.1c.ru/8.2/virtual-resource-system"
		xmlns:xs="http://www.w3.org/2001/XMLSchema"
		xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
		base="/imcp"
		ib="Srvr=&quot;$Server&quot;;Ref=&quot;$Base&quot;;"
		enable="false">
	<httpServices publishByDefault="false"
			publishExtensionsByDefault="false">
		<service name="imcp_API"
				rootUrl="imcp"
				enable="true"
				reuseSessions="autouse"
				sessionMaxAge="20"
				poolSize="10"
				poolTimeout="5"/>
	</httpServices>
	<standardOdata enable="false"/>
	<ws enable="false"/>
</point>
"@
    [IO.File]::WriteAllText((Join-Path $AppDir 'default.vrd'), $vrd, (New-Object Text.UTF8Encoding($true)))

    New-WebAppPool -Name $Name | Out-Null
    Set-ItemProperty "IIS:\AppPools\$Name" -Name managedRuntimeVersion -Value ''
    Set-ItemProperty "IIS:\AppPools\$Name" -Name enable32BitAppOnWin64 -Value $false
    Write-Line "Пул $Name создан"
    & icacls.exe $Dir /grant "IIS AppPool\${Name}:(OI)(CI)RX" /Q | Out-Null

    $cert = New-SelfSignedCertificate -Subject 'CN=localhost' -TextExtension @('2.5.29.17={text}DNS=localhost&IPAddress=127.0.0.1') -CertStoreLocation Cert:\LocalMachine\My -FriendlyName $CertName `
        -KeyAlgorithm RSA -KeyLength 2048 -HashAlgorithm SHA256 -KeyExportPolicy NonExportable -NotAfter (Get-Date).AddYears(2)
    $pem = "-----BEGIN CERTIFICATE-----`n" + [Convert]::ToBase64String($cert.RawData, 'InsertLineBreaks').Replace("`r", '') + "`n-----END CERTIFICATE-----`n"
    [IO.File]::WriteAllText((Join-Path $Dir 'localhost.pem'), $pem)
    Write-Line "Сертификат создан, действует до $($cert.NotAfter.ToString('dd.MM.yyyy'))"

    New-Item "IIS:\Sites\$Name" -Bindings @{ protocol = 'https'; bindingInformation = "127.0.0.1:${Port}:" } -PhysicalPath $SiteDir | Out-Null
    Set-ItemProperty "IIS:\Sites\$Name" -Name applicationPool -Value $Name
    New-WebApplication -Site $Name -Name 'imcp' -PhysicalPath $AppDir -ApplicationPool $Name | Out-Null
    $netsh = netsh http add sslcert ipport=127.0.0.1:$Port certhash=$($cert.Thumbprint) appid=$AppId certstorename=MY
    if ($LASTEXITCODE -ne 0) { throw "Сертификат не привязан: $($netsh -join ' ')" }

    if (-not (Get-WebConfigurationProperty -PSPath $AppHost -Filter "$Restriction/add[@path='$Dll']" -Name 'path' -ErrorAction SilentlyContinue)) {
        Add-WebConfiguration -PSPath $AppHost -Filter $Restriction -Value @{ path = $Dll; allowed = $true; description = "Incode MCP: 1C $PlatformVersion" }
        '{"restrictionAdded": true}' | Out-File $State -Encoding ascii
        Write-Line "Модуль 1С $PlatformVersion разрешён в IIS"
    } else { Write-Line "Модуль 1С $PlatformVersion уже был разрешён в IIS" }

    Add-WebConfiguration -PSPath $AppHost -Location $Location -Filter 'system.webServer/handlers' -AtIndex 0 -Value @{
        name = '1C Web-service Extension'; path = '*'; verb = '*'; modules = 'IsapiModule'
        scriptProcessor = $Dll; resourceType = 'Unspecified'; requireAccess = 'None'
    }
    # Иначе IIS подменяет ответы 1С с кодами 4xx своими страницами.
    Set-WebConfigurationProperty -PSPath $AppHost -Location $Location -Filter 'system.webServer/httpErrors' -Name existingResponse -Value 'PassThrough'

    Start-Website -Name $Name -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    Write-Line "Сайт $Name : $((Get-Website -Name $Name).State), https://127.0.0.1:$Port/imcp"
    $code = & curl.exe -s -k -o NUL -m 40 -w '%{http_code}' "https://127.0.0.1:$Port/imcp/hs/imcp/v1/ping"
    Write-Line "Ответ без пароля: $code (ожидается 401)"
    Write-Line 'Готово.'
} catch {
    Write-Line "ОШИБКА: $($_.Exception.Message)"
    Write-Line "Строка: $($_.InvocationInfo.ScriptLineNumber)"
} finally { Save-Result }
