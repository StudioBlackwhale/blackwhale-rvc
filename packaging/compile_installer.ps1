param([string]$Scratch = (Join-Path $env:TEMP 'Blackwhale-RVC-build'))
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$stage = Join-Path $Scratch 'stage'
$release = Join-Path $root 'release'
$engineDir = Join-Path $Scratch 'setup-engine'
$env:TEMP = Join-Path $Scratch 'compiler-temp'
$env:TMP = $env:TEMP
$null = New-Item -ItemType Directory -Force -Path $env:TEMP, $release, $engineDir
# Direct invocation must enforce the dual-runtime gate too.
& "$PSScriptRoot\build_dml_runtime.ps1" -Root $stage -ValidateOnly
& "$stage\runtime\python.exe" -B "$PSScriptRoot\verify_dpdfnet_runtime.py"
if ($LASTEXITCODE -ne 0) { throw 'Packaged DPDFNet verification failed' }
& "$PSScriptRoot\build_uninstall_wizard.ps1" -Scratch $Scratch
& "$root\sign.ps1" -File "$Scratch\uninstall-wizard-build\Uninstall.exe"
$iscc = if ($env:INNO_ISCC) { $env:INNO_ISCC } else { (Get-Command 'ISCC.exe' -ErrorAction Stop).Source }
if (!(Test-Path -LiteralPath $iscc -PathType Leaf)) { throw 'Set INNO_ISCC to the Inno Setup compiler path.' }
& $iscc "/DPayload=$stage" "/DOutput=$engineDir" "/DUninstallUI=$Scratch\uninstall-wizard-build\Uninstall.exe" "$root\packaging\installer.iss" *> "$root\records\installer-build.log"
if ($LASTEXITCODE -ne 0) { throw 'Installer build failed; see records\installer-build.log' }
& "$root\sign.ps1" -File "$engineDir\Blackwhale-RVCv2-Client-3.1.3-Setup.exe"
& "$PSScriptRoot\build_setup_wizard.ps1" -Scratch $Scratch -Engine "$engineDir\Blackwhale-RVCv2-Client-3.1.3-Setup.exe" -Output "$release\Blackwhale-RVCv2-Client-3.1.3-Setup.exe"
& "$root\sign.ps1" -File "$release\Blackwhale-RVCv2-Client-3.1.3-Setup.exe"
Get-ChildItem -LiteralPath $release -Filter '*Setup.exe' | Get-FileHash -Algorithm SHA256 | ConvertTo-Json | Set-Content "$release\SHA256.json" -Encoding utf8
Get-ChildItem -LiteralPath $release | Select-Object Name,Length | ConvertTo-Json
