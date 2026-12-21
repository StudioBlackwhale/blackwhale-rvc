param(
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [ValidateSet('unified')]
    [string]$Layout='unified'
)
$ErrorActionPreference='Stop'
$root=[IO.Path]::GetFullPath($ProjectRoot)
$compiler=Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$source=Join-Path $PSScriptRoot 'DevLauncher.cs'
$icon=Join-Path $root 'rvc_ui_layout_prototype\app_icon_outlined.ico'
& $compiler /nologo /codepage:65001 /target:winexe /platform:x64 /optimize+ "/out:$root\BlackwhaleRVC-Dev.exe" "/win32icon:$icon" "/win32manifest:$PSScriptRoot\development-launcher.manifest" /reference:System.Windows.Forms.dll /reference:System.Runtime.Serialization.dll $source "$PSScriptRoot\..\packaging\LauncherText.cs"
if($LASTEXITCODE -ne 0){throw 'Development launcher compilation failed.'}
Get-FileHash -LiteralPath "$root\BlackwhaleRVC-Dev.exe"
