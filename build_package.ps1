param(
    [Parameter(Mandatory = $true)][ValidateSet('unified')][string]$Layout,
    [Parameter(Mandatory = $true)][string]$Scratch,
    [string]$PreviousManifest = $env:BLACKWHALE_PREVIOUS_MANIFEST,
    [switch]$AsioRedistributionConfirmed,
    [switch]$SingleSlice,
    [ValidateSet('cuda','cpu')][string]$TorchVariant = 'cuda',
    [string]$OnlineTag,
    [string]$OnlineDir,
    [string]$OnlineRepo = 'StudioBlackwhale/blackwhale-rvc'
)
$Layout = $Layout.ToLowerInvariant()
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$source = Join-Path $root 'source'
$stage = Join-Path $Scratch 'stage'
$release = Join-Path $root 'release'
$online = @{}
if ($PSBoundParameters.ContainsKey('OnlineTag') -or $PSBoundParameters.ContainsKey('OnlineDir') -or $PSBoundParameters.ContainsKey('OnlineRepo')) {
    . "$root\packaging\online\OnlineBuild.ps1"
    $online = Get-BlackwhaleOnlineOptions -Tag $OnlineTag -Repo $OnlineRepo -Directory $OnlineDir -DefaultParent $release -Stage $stage
}
# Fail before changing a stage if this is a source-only checkout.
if (-not $PreviousManifest) { $PreviousManifest = Join-Path $root 'records\payload-manifest-3.1.3.json' }
$required = @("$root\sign.ps1", "$root\records\branded-final-tests.json",
              "$root\records\release-source-approved.json", $PreviousManifest,
              "$source\.env", "$source\LICENSE", "$source\rvc_ui_layout_prototype\app_icon_outlined.ico",
              "$stage\runtime\python.exe", "$Scratch\vbcable\VBCABLE_Setup_x64.exe",
              "$root\vendor\VB-Audio-licensing.html", "$root\vendor\VB-Audio-terms.html")
$missing = @($required | Where-Object { -not (Test-Path -LiteralPath $_ -PathType Leaf) })
if ($missing.Count) { throw ("A prepared release workspace is required. See packaging/REVIEW-GUIDE.md. Missing files " + ($missing -join ', ')) }
. "$root\packaging\release_evidence.ps1"
$tests = Get-Content -LiteralPath "$root\records\branded-final-tests.json" -Raw -Encoding UTF8 | ConvertFrom-Json
Assert-ReleaseRegression $tests
$null = New-Item -ItemType Directory -Force -Path $release
$installerOptions = @{}
$hasChatterbox = Test-Path -LiteralPath "$stage\assets\chatterbox" -PathType Container
$lockName = if ($hasChatterbox) { 'runtime-314-chatterbox.lock' } else { 'runtime-314.lock' }
if ($TorchVariant -eq 'cpu') { $lockName = $lockName.Replace('.lock', '-cpu.lock') }
$lockArgs = @('--torch-variant', $TorchVariant, '--lock', (Join-Path "$root\packaging" $lockName))
if ($PreviousManifest) { $installerOptions.PreviousManifest = $PreviousManifest }
if ($hasChatterbox) { $SingleSlice = $true }
if ($SingleSlice) { $installerOptions.SingleSlice = $true }
& "$stage\runtime\python.exe" -I -B "$root\packaging\payload_manifest.py" $stage --layout $Layout --check-only @lockArgs
if ($LASTEXITCODE -ne 0) { throw 'Staged runtime layout validation failed' }
& "$root\packaging\build_launcher.ps1" -Target $source -Layout $Layout
# Keep upstream separation tools, training and translation utilities in the
# source archive. None of these modules is used by the desktop client.
$sourceOnlyDirs = @('infer\modules\train','infer\lib\train','infer\lib\uvr5_pack','infer\modules\uvr5')
$sourceOnlyFiles = @('i18n\locale_diff.py','i18n\scan_i18n.py','rvc_ui_layout_prototype\realtime_audio_worker.py')
$skipDirs = @($sourceOnlyDirs | ForEach-Object { Join-Path $source $_ })
$skipFiles = @($sourceOnlyFiles | ForEach-Object { Join-Path $source $_ })
foreach ($folder in @('configs','i18n','infer','rvc_ui_layout_prototype','licenses')) {
    & robocopy "$source\$folder" "$stage\$folder" /E /MT:8 /R:1 /W:1 /XJ /XD __pycache__ .git @skipDirs /XF @skipFiles *.pyc *.log .gitignore presets.json ui_state.json compute.json chatterbox_options.json whale-curve-source.txt /NJH /NJS /NFL /NDL /NP
    if ($LASTEXITCODE -gt 7) { throw "Payload copy failed: $folder" }
}
$null = New-Item -ItemType Directory -Force -Path "$stage\tools", "$stage\docs", "$stage\vendor\VB-CABLE"
foreach ($name in @('cuda_graph.py','prepare_onnx_cache.py','verify_onnx_export.py','dpdfnet_stream.py','dpdfnet_cuda.py','realtime_denoise.py','build_f0_profile.py','create_launcher_shortcut.ps1','cable_setup.py','audio_setup_errors.py','audio_setup_messages.json','windows_audio_endpoints.py','audio_elevation.py','clean_uninstall.py','setup_preferences.py')) {
    Copy-Item -LiteralPath "$source\tools\$name" -Destination "$stage\tools\$name" -Force
}
& robocopy "$source\tools\torchgate" "$stage\tools\torchgate" /E /R:1 /W:1 /XD __pycache__ /XF *.pyc /NJH /NJS /NFL /NDL /NP
if ($LASTEXITCODE -gt 7) { throw 'TorchGate copy failed' }
foreach ($name in @('.env','LICENSE','BlackwhaleRVC.exe','start.exe')) {
    Copy-Item -LiteralPath "$source\$name" -Destination "$stage\$name" -Force
}
$readme = Join-Path $source 'README.txt'
if (-not (Test-Path -LiteralPath $readme)) { $readme = Join-Path $source 'README.md' }
Copy-Item -LiteralPath $readme -Destination "$stage\docs\UPSTREAM-README.md" -Force
& "$stage\runtime\python.exe" -I -B "$root\packaging\stage_notices.py" $stage
if ($LASTEXITCODE -ne 0) { throw 'Release notice or sample verification failed' }
Copy-Item -LiteralPath "$root\packaging\COPYRIGHT-NOTICE.txt" -Destination "$stage\COPYRIGHT-NOTICE.txt" -Force
& robocopy "$Scratch\vbcable" "$stage\vendor\VB-CABLE" /E /R:1 /W:1 /NJH /NJS /NFL /NDL /NP
if ($LASTEXITCODE -gt 7) { throw 'VB-CABLE copy failed' }
Copy-Item -LiteralPath "$root\vendor\VB-Audio-licensing.html","$root\vendor\VB-Audio-terms.html" -Destination "$stage\vendor\VB-CABLE" -Force
$hash = (Get-FileHash -LiteralPath "$stage\vendor\VB-CABLE\VBCABLE_Setup_x64.exe" -Algorithm SHA256).Hash
[System.IO.File]::WriteAllText("$root\packaging\vendor_hash.iss", "#define CableSetupSHA256 `"$hash`"`r`n")
$forbidden = $sourceOnlyDirs + $sourceOnlyFiles + @('tools\rvc_for_realtime.py','rvc-build.json','BlackwhaleRVC-Dev.exe','rvc_ui_layout_prototype\presets.json','rvc_ui_layout_prototype\ui_state.json','rvc_ui_layout_prototype\chatterbox_options.json','rvc_ui_layout_prototype\brand\whale-curve-source.txt','rvc_ui_layout_prototype\compute.json','tests','docs\measurements','.git','before')
foreach ($path in $forbidden) { if (Test-Path -LiteralPath "$stage\$path") { throw "Private/non-release payload detected: $path" } }
# The shared signed-build and final readback checks validate the full application inventory.
& "$root\packaging\compile_installer.ps1" -Scratch $Scratch -Layout $Layout -TorchVariant $TorchVariant -AsioRedistributionConfirmed:$AsioRedistributionConfirmed @installerOptions @online
