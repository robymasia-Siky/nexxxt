$ErrorActionPreference = "Stop"
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectDir

$env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")

$LogsDir = Join-Path $ProjectDir "logs"
New-Item -ItemType Directory -Force -Path $LogsDir | Out-Null

$StrataExe = Join-Path $env:LOCALAPPDATA "Strata\terminal\current\bin\strata.exe"
if (-not (Test-Path $StrataExe)) { $StrataExe = "strata" }
$StrataProfile = Join-Path $env:LOCALAPPDATA "Strata\install\strata-qwen4-35b-a3b-gsq-rco-iq3_xxs-abliterated.json"
$StrataUrl = "http://127.0.0.1:8080/v1/models"

$AppExe = Join-Path $ProjectDir ".venv\Scripts\qwen4-app.exe"
$AppUrl = "http://127.0.0.1:8765"

function Test-Url($url) {
    try {
        $null = Invoke-RestMethod -Uri $url -TimeoutSec 2
        return $true
    } catch {
        return $false
    }
}

if (-not (Test-Url $StrataUrl)) {
    Write-Host "Avvio Strata (Qwen4-35B-A3B abliterated)..." -ForegroundColor Cyan
    Start-Process -FilePath $StrataExe `
        -ArgumentList @("serve", "--profile", "`"$StrataProfile`"") `
        -RedirectStandardOutput (Join-Path $LogsDir "strata-stdout.log") `
        -RedirectStandardError (Join-Path $LogsDir "strata-stderr.log") `
        -WindowStyle Minimized

    Write-Host "Attendo il caricamento del modello in memoria (1-3 minuti al primo avvio)..." -ForegroundColor Yellow
    $waited = 0
    while (-not (Test-Url $StrataUrl) -and $waited -lt 300) {
        Start-Sleep -Seconds 3
        $waited += 3
        Write-Host -NoNewline "."
    }
    Write-Host ""
    if (-not (Test-Url $StrataUrl)) {
        Write-Host "Strata non ha risposto entro 300s. Controlla logs\strata-stderr.log" -ForegroundColor Red
        Read-Host "Premi Invio per uscire"
        exit 1
    }
}

if (-not (Test-Url "$AppUrl/api/status")) {
    Write-Host "Avvio Qwen4-Agent App..." -ForegroundColor Cyan
    if (Test-Path $AppExe) {
        Start-Process -FilePath $AppExe `
            -WorkingDirectory $ProjectDir `
            -RedirectStandardOutput (Join-Path $LogsDir "app-stdout.log") `
            -RedirectStandardError (Join-Path $LogsDir "app-stderr.log") `
            -WindowStyle Hidden
    } else {
        Start-Process -FilePath "uv" `
            -ArgumentList @("run", "qwen4-app") `
            -WorkingDirectory $ProjectDir `
            -RedirectStandardOutput (Join-Path $LogsDir "app-stdout.log") `
            -RedirectStandardError (Join-Path $LogsDir "app-stderr.log") `
            -WindowStyle Hidden
    }

    $waited = 0
    while (-not (Test-Url "$AppUrl/api/status") -and $waited -lt 30) {
        Start-Sleep -Milliseconds 500
        $waited += 0.5
    }
    if (-not (Test-Url "$AppUrl/api/status")) {
        Write-Host "L'app non si e avviata. Controlla logs\app-stderr.log" -ForegroundColor Red
        Read-Host "Premi Invio per uscire"
        exit 1
    }
}

$edgePaths = @(
    "$env:ProgramFiles (x86)\Microsoft\Edge\Application\msedge.exe",
    "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe"
)
$chromePaths = @(
    "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
    "$env:ProgramFiles (x86)\Google\Chrome\Application\chrome.exe",
    "$env:LocalAppData\Google\Chrome\Application\chrome.exe"
)

$CacheBust = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
$LaunchUrl = "$AppUrl/?v=$CacheBust"
$browser = ($edgePaths + $chromePaths) | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($browser) {
    Start-Process -FilePath $browser -ArgumentList @("--start-maximized", "--disable-http-cache", "--app=$LaunchUrl")
} else {
    Start-Process $LaunchUrl
}
