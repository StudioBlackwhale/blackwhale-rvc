param(
    [Parameter(Mandatory = $true)][ValidateSet('unified')][string]$Layout,
    [Parameter(Mandatory = $true)][string]$Scratch,
    [switch]$EnableUpgradeTrial,
    [string]$PreviousManifest = $env:BLACKWHALE_PREVIOUS_MANIFEST,
    [switch]$UnsignedLocal,
    [switch]$AsioRedistributionConfirmed,
    [switch]$SingleSlice,
    [ValidateSet('cuda','cpu')][string]$TorchVariant = 'cuda',
    [string]$OnlineTag,
    [string]$OnlineDir,
    [string]$OnlineRepo = 'StudioBlackwhale/blackwhale-rvc'
)
$Layout = $Layout.ToLowerInvariant()
$ErrorActionPreference = 'Stop'
$autoUpgrade = !$EnableUpgradeTrial
if ($EnableUpgradeTrial -and ($UnsignedLocal -or $SingleSlice)) {
    throw 'The isolated upgrade trial requires unified layout and cannot build the ordinary wrapper.'
}
# An immutable, hash-pinned baseline may live next to the release records.
# Do not select the generated payload-manifest.json that this build replaces.
if (!$PreviousManifest) { $PreviousManifest = Join-Path (Split-Path $PSScriptRoot -Parent) 'records\payload-manifest-3.1.3.json' }
if (!$PreviousManifest -or !(Test-Path -LiteralPath $PreviousManifest -PathType Leaf)) {
    throw 'Pass -PreviousManifest or BLACKWHALE_PREVIOUS_MANIFEST with the approved 3.1.3 payload manifest.'
}
$PreviousManifest = (Get-Item -LiteralPath $PreviousManifest).FullName
$root = Split-Path $PSScriptRoot -Parent
$stage = Join-Path $Scratch 'stage'
$release = Join-Path $root 'release'
$records = Join-Path $root 'records'
$buildRoot = $Scratch
$hasChatterbox = Test-Path -LiteralPath "$stage\assets\chatterbox" -PathType Container
if ($hasChatterbox -and !$EnableUpgradeTrial) { $SingleSlice = $true }
if ($UnsignedLocal) {
    $release = Join-Path $Scratch 'local-setup'
    $records = Join-Path $Scratch 'records'
}
$online = @{}
if ($PSBoundParameters.ContainsKey('OnlineTag') -or $PSBoundParameters.ContainsKey('OnlineDir') -or $PSBoundParameters.ContainsKey('OnlineRepo')) {
    . "$PSScriptRoot\online\OnlineBuild.ps1"
    $online = Get-BlackwhaleOnlineOptions -Tag $OnlineTag -Repo $OnlineRepo -Directory $OnlineDir -DefaultParent $release -Stage $stage
}
if ($online.Count) {
    if ($EnableUpgradeTrial) { throw 'The isolated upgrade trial cannot create an online setup.' }
    $SingleSlice = $true
}
if ($EnableUpgradeTrial) {
    # A trial must not publish, sign or replace release installers or release records.
    $buildRoot = Join-Path $Scratch ('upgrade-trial-' + [guid]::NewGuid().ToString('N'))
    $records = Join-Path $buildRoot 'records'
    $null = New-Item -ItemType Directory -Path $records -Force
} else {
    $null = New-Item -ItemType Directory -Path $release, $records -Force
}
if ($PreviousManifest -eq [IO.Path]::GetFullPath((Join-Path $records 'payload-manifest.json'))) {
    throw 'The baseline manifest must be separate from the generated payload manifest.'
}
$engineDir = Join-Path $buildRoot 'setup-engine'
$env:TEMP = Join-Path $Scratch 'compiler-temp'
$env:TMP = $env:TEMP
$null = New-Item -ItemType Directory -Force -Path $env:TEMP, $engineDir
# Keep direct signed builds and build_package.ps1 on the same source checks.
if (!$UnsignedLocal -and !$EnableUpgradeTrial) {
    . "$PSScriptRoot\release_evidence.ps1"
    Assert-ReleaseRegression (Get-Content -LiteralPath "$records\branded-final-tests.json" -Raw -Encoding UTF8 | ConvertFrom-Json)
    $null = Assert-ReleaseSources "$root\source" $stage "$records\release-source-approved.json"
}
# Direct invocation must pass the same runtime checks as build_package.ps1.
$python = "$stage\runtime\python.exe"
$lockName = if ($hasChatterbox) { 'runtime-314-chatterbox.lock' } else { 'runtime-314.lock' }
if ($TorchVariant -eq 'cpu') { $lockName = $lockName.Replace('.lock', '-cpu.lock') }
$lockArgs = @('--torch-variant', $TorchVariant, '--lock', (Join-Path $PSScriptRoot $lockName))
& $python -I -B "$PSScriptRoot\payload_manifest.py" $stage --layout $Layout --check-only @lockArgs
if ($LASTEXITCODE -ne 0) { throw 'Staged runtime layout validation failed' }
# The client uses module imports, never these environment-bound console launchers.
& $python -I -B "$PSScriptRoot\prepare_stage_cli.py" $stage --torch-variant $TorchVariant --apply
if ($LASTEXITCODE -ne 0) { throw 'Staged console wrapper inventory failed' }
& $python -I -B "$PSScriptRoot\verify_reviewed_runtime.py" $stage --torch-variant $TorchVariant
if ($LASTEXITCODE -ne 0) { throw 'The staged libraries or notices differ from the reviewed set.' }
& $python -I -B "$PSScriptRoot\stage_native.py" verify --runtime "$stage\runtime"
if ($LASTEXITCODE -ne 0) { throw 'ONNX Runtime or vendor component verification failed' }
& $python -I -B "$PSScriptRoot\verify_dpdfnet_runtime.py" --layout $Layout --torch-variant $TorchVariant
if ($LASTEXITCODE -ne 0) { throw 'Packaged model verification failed' }
& $python -I -B "$PSScriptRoot\payload_manifest.py" $stage "$records\payload-manifest.json" --layout $Layout @lockArgs
if ($LASTEXITCODE -ne 0) { throw 'Payload manifest failed' }
if (!$UnsignedLocal -and !$EnableUpgradeTrial) {
    $audioOptions = @()
    if ($AsioRedistributionConfirmed) { $audioOptions += '--asio-confirmed' }
    & $python -I -B "$PSScriptRoot\check_portaudio.py" "$records\payload-manifest.json" @audioOptions
    if ($LASTEXITCODE -ne 0) { throw 'PortAudio release approval check failed.' }
}
$upgradeDir = Join-Path $buildRoot 'migration'
& $python -I -B "$PSScriptRoot\build_upgrade_inputs.py" $stage $PreviousManifest "$records\payload-manifest.json" $upgradeDir
if ($LASTEXITCODE -ne 0) { throw 'Building embedded upgrade inputs failed.' }
$upgradeArgs = @("/DUpgradeInputs=$upgradeDir")
if ($autoUpgrade) { $upgradeArgs += '/DAutoUpgrade=1' }
if ($SingleSlice) { $upgradeArgs += '/DSingleSlice=1' }

& "$PSScriptRoot\build_uninstall_wizard.ps1" -Scratch $buildRoot
if (!$EnableUpgradeTrial -and !$UnsignedLocal) {
    & "$root\sign.ps1" -File "$buildRoot\uninstall-wizard-build\Uninstall.exe"
}
$iscc = if ($env:INNO_ISCC) { $env:INNO_ISCC } else { (Get-Command 'ISCC.exe' -ErrorAction Stop).Source }
if (!(Test-Path -LiteralPath $iscc -PathType Leaf)) { throw 'Set INNO_ISCC to the Inno Setup compiler path.' }
& $iscc @upgradeArgs "/DPayload=$stage" "/DOutput=$engineDir" "/DUninstallUI=$buildRoot\uninstall-wizard-build\Uninstall.exe" "$root\packaging\installer.iss" *> "$records\installer-build.log"
if ($LASTEXITCODE -ne 0) { throw "Installer build failed. See $records\installer-build.log" }
if ($EnableUpgradeTrial) {
    $trial = Get-Item -LiteralPath "$engineDir\Blackwhale-RVCv2-Client-4.0-Setup.exe"
    [ordered]@{trial_only=$true; signed=$false; engine=$trial.FullName; bytes=$trial.Length;
        sha256=(Get-FileHash -LiteralPath $trial.FullName).Hash; records=$records} | ConvertTo-Json
    return
}
$engine = Join-Path $engineDir 'Blackwhale-RVCv2-Client-4.0-Setup.exe'
$wrapper = Join-Path $release 'Blackwhale-RVCv2-Client-4.0-Setup.exe'
$slice = $null
if ($SingleSlice) {
    $slices = @(Get-ChildItem -LiteralPath $engineDir -Filter '*.bin' -File)
    if ($slices.Count -ne 1 -or $slices[0].Name -cne 'Blackwhale-RVCv2-Client-4.0-Setup-1.bin') {
        throw 'Expected a single Inno data file.'
    }
    $slice = $slices[0].FullName
    if ($online.Count) {
        $wrapper = Join-Path $release 'Blackwhale-RVCv2-Client-4.0-OnlineSetup.exe'
    } else {
        # Only the offline pair needs the ZIP64 container.
        $wrapper = Join-Path $buildRoot 'Blackwhale-RVCv2-Client-4.0-Setup.exe'
    }
}
if (!$UnsignedLocal) { & "$root\sign.ps1" -File $engine }
& "$PSScriptRoot\build_setup_wizard.ps1" -Scratch $Scratch -Engine $engine -Output $wrapper -Slice $slice -UnsignedLocal:$UnsignedLocal -AutoUpgrade:$autoUpgrade -PayloadManifest "$records\payload-manifest.json" @online
if (!$UnsignedLocal) { & "$root\sign.ps1" -File $wrapper }
$artifact = $wrapper
if ($SingleSlice -and !$online.Count) {
    $artifact = Join-Path $release 'Blackwhale-RVCv2-Client-4.0-Setup.zip'
    & $python -I -B "$PSScriptRoot\build_setup_archive.py" $wrapper $slice $artifact "$Scratch\setup-wizard-build\slice.sha256"
    if ($LASTEXITCODE -ne 0) { throw 'ZIP64 packaging or verification failed.' }
}
Get-FileHash -LiteralPath $artifact -Algorithm SHA256 | ConvertTo-Json | Set-Content "$release\SHA256.json" -Encoding utf8
Get-ChildItem -LiteralPath $release | Select-Object Name,Length | ConvertTo-Json
