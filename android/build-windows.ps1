[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string[]]$Tasks = @(':app:testDebugUnitTest', ':app:assembleRelease')
)

$ErrorActionPreference = 'Stop'

$androidDir = $PSScriptRoot
$gradleWrapper = Join-Path $androidDir 'gradlew.bat'
$gradlePropertiesPath = Join-Path $androidDir 'gradle.properties'

if (-not (Test-Path -LiteralPath $gradleWrapper -PathType Leaf)) {
    throw "Gradle wrapper was not found: $gradleWrapper"
}

if (-not $Tasks -or @($Tasks | Where-Object { -not [string]::IsNullOrWhiteSpace($_) }).Count -ne $Tasks.Count) {
    throw 'Pass one or more Gradle task names, or use the default tasks.'
}

# gradlew.bat uses JAVA_HOME before PATH. Query that same Java runtime so the
# Gradle worker argument file is written in the encoding its launcher expects.
if (-not [string]::IsNullOrWhiteSpace($env:JAVA_HOME)) {
    $javaExe = Join-Path $env:JAVA_HOME 'bin\java.exe'
    if (-not (Test-Path -LiteralPath $javaExe -PathType Leaf)) {
        throw "JAVA_HOME does not contain bin\java.exe: $env:JAVA_HOME"
    }
}
else {
    $javaCommand = Get-Command 'java.exe' -ErrorAction Stop
    $javaExe = $javaCommand.Source
}

$previousErrorActionPreference = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
try {
    $javaProperties = (& $javaExe -XshowSettings:properties -version 2>&1 | ForEach-Object { $_.ToString() }) -join "`n"
    $javaExitCode = $LASTEXITCODE
}
finally {
    $ErrorActionPreference = $previousErrorActionPreference
}
if ($javaExitCode -ne 0) {
    throw "Could not query Java properties from $javaExe"
}

$encodingMatch = [regex]::Match($javaProperties, '(?m)^\s*sun\.jnu\.encoding\s*=\s*(\S+)\s*$')
if (-not $encodingMatch.Success) {
    throw "Java did not report sun.jnu.encoding; refusing to guess the worker argument-file encoding. Java: $javaExe"
}
$workerEncoding = $encodingMatch.Groups[1].Value

$gradleProperties = Get-Content -LiteralPath $gradlePropertiesPath -Raw -Encoding utf8
$jvmArgsMatch = [regex]::Match($gradleProperties, '(?m)^\s*org\.gradle\.jvmargs\s*=\s*(.*?)\s*$')
if (-not $jvmArgsMatch.Success -or [string]::IsNullOrWhiteSpace($jvmArgsMatch.Groups[1].Value)) {
    throw "org.gradle.jvmargs must be set in $gradlePropertiesPath so the task-specific encoding override preserves the project's JVM and memory settings."
}

# Keep the project's heap and other JVM options while replacing only the
# encoding that would otherwise make Java misread non-ASCII worker paths.
$baseJvmArgs = [regex]::Replace($jvmArgsMatch.Groups[1].Value, '(?i)(?:^|\s)-Dfile\.encoding=\S+', ' ').Trim()
$gradleJvmArgs = if ([string]::IsNullOrWhiteSpace($baseJvmArgs)) {
    "-Dfile.encoding=$workerEncoding"
}
else {
    "$baseJvmArgs -Dfile.encoding=$workerEncoding"
}

# If Android Studio's usual per-user SDK exists, expose it only to this script
# and the Gradle child process. Restore the caller's original state in finally.
$hadAndroidHome = Test-Path Env:ANDROID_HOME
$originalAndroidHome = $env:ANDROID_HOME
try {
    if ([string]::IsNullOrWhiteSpace($env:ANDROID_HOME)) {
        $defaultSdk = Join-Path $env:LOCALAPPDATA 'Android\Sdk'
        if (Test-Path -LiteralPath $defaultSdk -PathType Container) {
            $env:ANDROID_HOME = $defaultSdk
            Write-Host "Using local Android SDK for this build: $defaultSdk"
        }
    }

    Write-Host "Java worker path encoding: $workerEncoding"
    Write-Host "Gradle tasks: $($Tasks -join ', ')"

    Push-Location $androidDir
    try {
        $gradleArguments = @($Tasks) + @('--no-daemon', "-Dorg.gradle.jvmargs=$gradleJvmArgs")
        $previousErrorActionPreference = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try {
            & $gradleWrapper @gradleArguments
            $gradleExitCode = $LASTEXITCODE
        }
        finally {
            $ErrorActionPreference = $previousErrorActionPreference
        }
    }
    finally {
        Pop-Location
    }
}
finally {
    if ($hadAndroidHome) {
        [Environment]::SetEnvironmentVariable('ANDROID_HOME', $originalAndroidHome, 'Process')
    }
    else {
        [Environment]::SetEnvironmentVariable('ANDROID_HOME', $null, 'Process')
    }
}

if ($null -eq $gradleExitCode) {
    throw 'Gradle did not return an exit code.'
}
exit $gradleExitCode
