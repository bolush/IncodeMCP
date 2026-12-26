<#
Стенд: проверка исходников на пустой локальной базе, затем (с ключом -Live) установка в TEST_NUR.
Если локальная проверка нашла ошибку, до TEST_NUR дело не доходит.
Ключ -Live МЕНЯЕТ базу TEST_NUR: только с разрешения владельца.
#>
param([switch]$Live)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$build = Join-Path $root 'build.ps1'
$local = Join-Path (Split-Path -Parent $root) 'stand\empty'
foreach ($action in 'load', 'update') { & $build -Action $action -File $local }
$check = @()
try { & $build -Action check -File $local | Tee-Object -Variable check }
catch { throw 'Есть ошибки в модулях, установка в TEST_NUR отменена.' }
if (($check -join "`n") -notmatch 'Синтаксических ошибок не обнаружено') { throw 'Есть ошибки, установка в TEST_NUR отменена.' }
if ($Live) {
    $env:ONEC_PWD = ''
    foreach ($action in 'load', 'update') { & $build -Action $action -Server 1cSrv03 -Base TEST_NUR -User 'Главбух' }
}
