param([string]$Version = "1.0.1587.40")
$ErrorActionPreference = "Stop"
$names = @('Microsoft.Web.WebView2.Core.dll', 'Microsoft.Web.WebView2.WinForms.dll', 'WebView2Loader.dll')
$missing = @($names | Where-Object { -not (Test-Path -LiteralPath (Join-Path $PSScriptRoot $_)) })
if ($missing.Count -eq 0) { return }
$packageRoot = Join-Path (Split-Path -Parent $PSScriptRoot) "build\webview2-sdk-$Version"
New-Item -ItemType Directory -Path $packageRoot -Force | Out-Null
$archive = Join-Path $packageRoot 'webview2.zip'
$url = "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/$Version/microsoft.web.webview2.$Version.nupkg"
Invoke-WebRequest -Uri $url -OutFile $archive -UseBasicParsing
Expand-Archive -LiteralPath $archive -DestinationPath $packageRoot -Force
foreach ($name in $names) {
    $relative = if ($name -eq 'WebView2Loader.dll') { 'build\native\x64\WebView2Loader.dll' } else { "lib\net45\$name" }
    $source = Join-Path $packageRoot $relative
    if (-not (Test-Path -LiteralPath $source)) { throw "Missing SDK component: $relative" }
    Copy-Item -LiteralPath $source -Destination (Join-Path $PSScriptRoot $name) -Force
}
