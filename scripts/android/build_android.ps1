param(
    [string]$Python = "python",
    [string]$AndroidSdk = "",
    [switch]$SkipContracts,
    [switch]$SkipWeb,
    [switch]$Clean
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $root

function Resolve-AndroidSdk {
    param([string]$Explicit)
    if ($Explicit -and (Test-Path $Explicit)) { return (Resolve-Path $Explicit).Path }
    foreach ($candidate in @($env:ANDROID_HOME, $env:ANDROID_SDK_ROOT)) {
        if ($candidate -and (Test-Path $candidate)) { return (Resolve-Path $candidate).Path }
    }
    $localProps = Join-Path $root "android\local.properties"
    if (Test-Path $localProps) {
        $line = Get-Content $localProps | Where-Object { $_ -match '^sdk\.dir=' } | Select-Object -First 1
        if ($line) {
            $value = ($line -replace '^sdk\.dir=', '') -replace '\\:', ':' -replace '\\\\', '\'
            if (Test-Path $value) { return (Resolve-Path $value).Path }
        }
    }
    throw "Android SDK not found. Pass -AndroidSdk or set ANDROID_HOME."
}

$sdk = Resolve-AndroidSdk -Explicit $AndroidSdk

if (-not $SkipContracts) {
    Write-Host "==> Verify PC contract snapshots"
    & $Python (Join-Path $PSScriptRoot "export_contracts.py") --check
    if ($LASTEXITCODE -ne 0) { throw "Contract check failed. Use a Python with backend dependencies (SQLAlchemy, pydantic) or regenerate snapshots." }
}

if (-not $SkipWeb) {
    Write-Host "==> Build Android web entry"
    Push-Location (Join-Path $root "frontend")
    try {
        npm run build:android
        if ($LASTEXITCODE -ne 0) { throw "npm run build:android failed" }
    } finally {
        Pop-Location
    }
}

Write-Host "==> Assemble debug APK"
Push-Location (Join-Path $root "android")
try {
    if ($Clean) {
        .\gradlew.bat :app:clean --no-daemon --console=plain
        if ($LASTEXITCODE -ne 0) { throw "Gradle clean failed" }
    }
    .\gradlew.bat :app:assembleDebug --no-daemon --console=plain
    if ($LASTEXITCODE -ne 0) { throw "Gradle assembleDebug failed" }
} finally {
    Pop-Location
}

$distDir = Join-Path $root "android\dist"
New-Item -ItemType Directory -Force -Path $distDir | Out-Null
$apkSrc = Join-Path $root "android\app\build\outputs\apk\debug\app-debug.apk"
$apkDst = Join-Path $distDir "StoryForge-Android-Lite-debug.apk"
if (-not (Test-Path $apkSrc)) { throw "APK not produced: $apkSrc" }
Copy-Item $apkSrc $apkDst -Force

Write-Host "==> Verify APK structure and signature"
& $Python (Join-Path $PSScriptRoot "verify_apk.py") $apkDst --apksigner (Join-Path $sdk "build-tools\36.0.0\apksigner.bat") --json-out (Join-Path $distDir "apk-verify.json")
if ($LASTEXITCODE -ne 0) { throw "APK verification failed" }

Write-Host "==> APK"
Write-Host $apkDst
