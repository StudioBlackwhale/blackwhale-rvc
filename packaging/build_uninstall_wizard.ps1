param([string]$Scratch=(Join-Path $env:TEMP 'Blackwhale-RVC-build'),[switch]$Test)
$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot -Parent
$source = if (Test-Path -LiteralPath "$root\source\rvc_ui_layout_prototype\app_icon_outlined.ico") { "$root\source" } else { $root }
$work = Join-Path $Scratch 'uninstall-wizard-build'
$null=New-Item -ItemType Directory -Force -Path $work
$name=if($Test){'UninstallTest.exe'}else{'Uninstall.exe'}
$argsList=@('/nologo','/target:winexe','/platform:x64','/optimize+',"/out:$work\$name",
    "/win32icon:$source\rvc_ui_layout_prototype\app_icon_outlined.ico", "/win32manifest:$PSScriptRoot\launcher.manifest",
    '/reference:System.Windows.Forms.dll','/reference:System.Drawing.dll','/reference:System.Core.dll','/reference:System.Runtime.Serialization.dll','/reference:System.Web.Extensions.dll',
    "/resource:$source\rvc_ui_layout_prototype\app_icon_outlined.ico,app.ico")
if($Test){$argsList+='/define:TEST'}
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" @argsList "$PSScriptRoot\UninstallWizard.cs"
if($LASTEXITCODE -ne 0){throw 'Uninstaller UI compilation failed'}
if($Test){
    $p=Start-Process -FilePath "$work\$name" -ArgumentList '--self-test' -WindowStyle Hidden -Wait -PassThru
    if($p.ExitCode -ne 0){throw 'Uninstaller self-test failed'}
}
