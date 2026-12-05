[CmdletBinding(DefaultParameterSetName = 'Device')]
param(
    [Parameter(Mandatory, ParameterSetName = 'Device')]
    [ValidatePattern('^[A-Za-z0-9\[][A-Za-z0-9_.:\[\]-]*$')]
    [string]$Serial,

    [Parameter(Mandatory, ParameterSetName = 'Build')]
    [switch]$BuildOnly
)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot

function Find-Adb {
    $sdkPaths = @($env:ANDROID_HOME, $env:ANDROID_SDK_ROOT)
    $localProperties = Join-Path $project 'local.properties'
    if (Test-Path -LiteralPath $localProperties) {
        $entry = Select-String -LiteralPath $localProperties -Pattern '^\s*sdk\.dir\s*=\s*(.+)$' | Select-Object -First 1
        if ($entry) {
            $sdkPaths += ($entry.Matches[0].Groups[1].Value.Trim() -replace '\\([\\: =])', '$1')
        }
    }
    foreach ($sdk in $sdkPaths) {
        if ($sdk) {
            $candidate = Join-Path $sdk 'platform-tools\adb.exe'
            if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
        }
    }
    $command = Get-Command adb -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($command) { return $command.Source }
    throw 'ADB was not found. Install Android SDK Platform-Tools and set ANDROID_HOME or add adb to PATH.'
}

function Invoke-DeviceAdb {
    param([string[]]$Arguments)

    $output = & $adb -s $Serial @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "ADB command failed on $Serial (exit $LASTEXITCODE): $($Arguments[0]). $($output -join ' ')"
    }
    return $output
}

Push-Location -LiteralPath $project
try {
    & '.\gradlew.bat' ':app:verifyDebugApkAssets'
    if ($LASTEXITCODE -ne 0) { throw "Android build or APK verification failed (exit $LASTEXITCODE)." }
} finally {
    Pop-Location
}

$outputDirectory = Join-Path $project 'app\build\outputs\apk\debug'
$metadata = Get-Content -LiteralPath (Join-Path $outputDirectory 'output-metadata.json') -Raw | ConvertFrom-Json
$output = @($metadata.elements)
if ($metadata.applicationId -ne 'local.douyin.music' -or $metadata.variantName -ne 'debug' -or
    $output.Count -ne 1 -or $output[0].outputFile -notmatch '^[\w.-]+\.apk$') {
    throw 'Expected one debug APK for local.douyin.music from the current Android project.'
}
$apk = Get-Item -LiteralPath (Join-Path $outputDirectory $output[0].outputFile)
$package = $metadata.applicationId
$version = $output[0].versionName
$versionCode = $output[0].versionCode
Write-Host "Verified APK $version ($versionCode) at $($apk.FullName)"
Write-Host "SHA-256 $((Get-FileHash -LiteralPath $apk.FullName -Algorithm SHA256).Hash)"
if ($PSCmdlet.ParameterSetName -eq 'Build') { return }

$adb = Find-Adb
$state = (Invoke-DeviceAdb @('get-state') | Out-String).Trim()
if ($state -ne 'device') { throw "Device $Serial is not ready. Check adb devices -l and authorize USB debugging." }
$install = Invoke-DeviceAdb @('install', '-r', $apk.FullName)
if ($install -notcontains 'Success') { throw "APK installation did not report success on $Serial." }

$installed = Invoke-DeviceAdb @('shell', 'dumpsys', 'package', $package) | Out-String
$expectedVersion = [regex]::Escape([string]$version)
if ($installed -notmatch "(?m)^\s*versionCode=$versionCode\b" -or
    $installed -notmatch "(?m)^\s*versionName=$expectedVersion\s*$") {
    throw "The installed version does not match the verified APK ($version / $versionCode)."
}
$launch = Invoke-DeviceAdb @('shell', 'am', 'start', '-W', '-n', "$package/.MainActivity") | Out-String
if ($launch -notmatch '(?m)^\s*Status:\s*ok\s*$') { throw "The app did not report a successful launch on $Serial. $launch" }

Write-Host "Installed and launched $version on $Serial."
Write-Host 'On the device, open Search, find a song, tap it, and confirm you can hear the audio.'
$confirmation = Read-Host 'Type PASS only after you hear audio, or press Enter to mark the smoke test incomplete'
if ($confirmation -ne 'PASS') { throw 'Device smoke test incomplete: audible playback was not confirmed.' }
Write-Host "PASS: verified APK $version installed, launched, searched, and played audible audio on $Serial."
