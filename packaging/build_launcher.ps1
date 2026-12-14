param([string]$Target = "$PSScriptRoot\..\source")
$ErrorActionPreference = 'Stop'
$compiler = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
& $compiler /nologo /target:winexe /platform:x64 /optimize+ "/out:$Target\BlackwhaleRVC.exe" "/win32icon:$Target\rvc_ui_layout_prototype\app_icon_outlined.ico" "/win32manifest:$PSScriptRoot\launcher.manifest" /reference:System.Windows.Forms.dll "$PSScriptRoot\Launcher.cs"
if ($LASTEXITCODE -ne 0) { throw 'Launcher compilation failed' }
& $compiler /nologo /target:winexe /platform:x64 /optimize+ "/out:$Target\start.exe" "/win32icon:$Target\rvc_ui_layout_prototype\app_icon_outlined.ico" "/win32manifest:$PSScriptRoot\launcher.manifest" /reference:System.Windows.Forms.dll "$PSScriptRoot\CompatibilityLauncher.cs"
if ($LASTEXITCODE -ne 0) { throw 'Compatibility launcher compilation failed' }
Get-Item -LiteralPath "$Target\BlackwhaleRVC.exe" | Select-Object Name,@{n='Description';e={$_.VersionInfo.FileDescription}},@{n='Product';e={$_.VersionInfo.ProductName}} | ConvertTo-Json
