param(
    [string]$Target = "$PSScriptRoot\..\source",
    [Parameter(Mandatory=$true)]
    [ValidateSet('unified')]
    [string]$Layout
)
$ErrorActionPreference = 'Stop'
$compiler = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
$layoutDefine = '/define:BLACKWHALE_' + $Layout.ToUpperInvariant()
& $compiler /nologo /codepage:65001 $layoutDefine /target:winexe /platform:x64 /optimize+ "/out:$Target\BlackwhaleRVC.exe" "/win32icon:$Target\rvc_ui_layout_prototype\app_icon_outlined.ico" "/win32manifest:$PSScriptRoot\launcher.manifest" /reference:System.Windows.Forms.dll /reference:System.Runtime.Serialization.dll "$PSScriptRoot\Launcher.cs" "$PSScriptRoot\LauncherText.cs"
if ($LASTEXITCODE -ne 0) { throw 'Launcher compilation failed' }
& $compiler /nologo /codepage:65001 /target:winexe /platform:x64 /optimize+ "/out:$Target\start.exe" "/win32icon:$Target\rvc_ui_layout_prototype\app_icon_outlined.ico" "/win32manifest:$PSScriptRoot\launcher.manifest" /reference:System.Windows.Forms.dll /reference:System.Runtime.Serialization.dll "$PSScriptRoot\CompatibilityLauncher.cs" "$PSScriptRoot\LauncherText.cs"
if ($LASTEXITCODE -ne 0) { throw 'Compatibility launcher compilation failed' }
Get-Item -LiteralPath "$Target\BlackwhaleRVC.exe" | Select-Object Name,@{n='Description';e={$_.VersionInfo.FileDescription}},@{n='Product';e={$_.VersionInfo.ProductName}} | ConvertTo-Json
