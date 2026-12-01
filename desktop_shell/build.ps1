param()
$ErrorActionPreference = "Stop"
& (Join-Path $PSScriptRoot 'restore-webview2.ps1')
$compiler = Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path -LiteralPath $compiler)) { throw "The .NET Framework C# compiler is unavailable." }
$product = -join ([char[]](0x4E07, 0x80FD, 0x4E0B, 0x8F7D, 0x5668))
$icon = Join-Path (Split-Path -Parent $PSScriptRoot) "assets\universal-downloader.ico"
$output = Join-Path $PSScriptRoot "$product.exe"

function Assert-OutputWritable {
    param([string]$FilePath, [string]$DisplayName)
    if (-not (Test-Path -LiteralPath $FilePath)) { return }
    try {
        $stream = [System.IO.File]::Open($FilePath, [System.IO.FileMode]::Open, [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)
        $stream.Close()
    } catch {
        throw "无法写入目标文件「$DisplayName」（文件正被占用，请先关闭正在运行的桌面壳窗口后重试）：$FilePath"
    }
}

Assert-OutputWritable -FilePath $output -DisplayName "$product.exe"

$arguments = @(
    '/nologo', '/target:winexe', '/platform:x64', '/optimize+',
    "/out:$output", "/win32icon:$icon",
    '/reference:System.dll', '/reference:System.Core.dll',
    '/reference:System.Drawing.dll', '/reference:System.Windows.Forms.dll',
    '/reference:System.Net.Http.dll',
    "/reference:$(Join-Path $PSScriptRoot 'Microsoft.Web.WebView2.Core.dll')",
    "/reference:$(Join-Path $PSScriptRoot 'Microsoft.Web.WebView2.WinForms.dll')",
    (Join-Path $PSScriptRoot 'UniversalDownloaderShell.cs')
)
& $compiler @arguments
if ($LASTEXITCODE -ne 0) { throw "Desktop shell build failed: $LASTEXITCODE" }
Get-FileHash -LiteralPath $output -Algorithm SHA256
