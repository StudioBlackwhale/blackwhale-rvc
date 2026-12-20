param(
    [Parameter(Mandatory = $true)][ValidateSet('unified')][string]$Layout,
    [Parameter(Mandatory = $true)][string]$Scratch,
    [string]$PreviousManifest = $env:BLACKWHALE_PREVIOUS_MANIFEST,
    [switch]$SingleSlice
)
$Layout = $Layout.ToLowerInvariant()
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$source = Join-Path $root 'source'
$stage = Join-Path $Scratch 'stage'
$release = Join-Path $root 'release'
$tests = Get-Content -LiteralPath "$root\records\branded-final-tests.json" -Raw | ConvertFrom-Json
if (-not $tests.successful -or $tests.run -lt 552) { throw 'The full branded-host regression suite must pass before packaging.' }
$null = New-Item -ItemType Directory -Force -Path $release
$installerOptions = @{}
$hasChatterbox = Test-Path -LiteralPath "$stage\assets\chatterbox" -PathType Container
$lockName = if ($hasChatterbox) { 'runtime-314-chatterbox.lock' } else { 'runtime-314.lock' }
$lockArgs = @('--lock', (Join-Path "$root\packaging" $lockName))
if ($PreviousManifest) { $installerOptions.PreviousManifest = $PreviousManifest }
if ($hasChatterbox) { $SingleSlice = $true }
if ($SingleSlice) { $installerOptions.SingleSlice = $true }
& "$stage\runtime\python.exe" -I -B "$root\packaging\payload_manifest.py" $stage --layout $Layout --check-only @lockArgs
if ($LASTEXITCODE -ne 0) { throw 'Staged runtime layout validation failed' }
& "$root\packaging\build_launcher.ps1" -Target $source -Layout $Layout
foreach ($folder in @('configs','i18n','infer','rvc_ui_layout_prototype','licenses')) {
    & robocopy "$source\$folder" "$stage\$folder" /E /MT:8 /R:1 /W:1 /XD __pycache__ .git /XF *.pyc *.log .gitignore presets.json ui_state.json compute.json whale-curve-source.txt /NJH /NJS /NFL /NDL /NP
    if ($LASTEXITCODE -gt 7) { throw "Payload copy failed: $folder" }
}
$null = New-Item -ItemType Directory -Force -Path "$stage\tools", "$stage\docs", "$stage\vendor\VB-CABLE"
foreach ($name in @('cuda_graph.py','prepare_onnx_cache.py','verify_onnx_export.py','dpdfnet_stream.py','dpdfnet_cuda.py','realtime_denoise.py','rvc_for_realtime.py','build_f0_profile.py','create_launcher_shortcut.ps1','cable_setup.py','audio_setup_errors.py','audio_setup_messages.json','windows_audio_endpoints.py','audio_elevation.py','clean_uninstall.py','setup_preferences.py')) {
    Copy-Item -LiteralPath "$source\tools\$name" -Destination "$stage\tools\$name" -Force
}
& robocopy "$source\tools\torchgate" "$stage\tools\torchgate" /E /R:1 /W:1 /XD __pycache__ /XF *.pyc /NJH /NJS /NFL /NDL /NP
if ($LASTEXITCODE -gt 7) { throw 'TorchGate copy failed' }
foreach ($name in @('.env','BlackwhaleRVC.exe','start.exe')) {
    Copy-Item -LiteralPath "$source\$name" -Destination "$stage\$name" -Force
}
$readme = Join-Path $source 'README.txt'
if (-not (Test-Path -LiteralPath $readme)) { $readme = Join-Path $source 'README.md' }
Copy-Item -LiteralPath $readme -Destination "$stage\docs\UPSTREAM-README.md" -Force
Copy-Item -LiteralPath "$root\packaging\install-notice.txt" -Destination "$stage\docs\INSTALL-NOTICE.txt" -Force
Copy-Item -LiteralPath "$root\packaging\README-KO.txt" -Destination "$stage\README-KO.txt" -Force
Copy-Item -LiteralPath "$root\packaging\COPYRIGHT-NOTICE.txt" -Destination "$stage\COPYRIGHT-NOTICE.txt" -Force
Copy-Item -LiteralPath "$root\release\업데이트 안내.txt" -Destination "$stage\docs\UPDATE-2.0.0.txt" -Force
& robocopy "$Scratch\vbcable" "$stage\vendor\VB-CABLE" /E /R:1 /W:1 /NJH /NJS /NFL /NDL /NP
if ($LASTEXITCODE -gt 7) { throw 'VB-CABLE copy failed' }
Copy-Item -LiteralPath "$root\vendor\VB-Audio-licensing.html","$root\vendor\VB-Audio-terms.html" -Destination "$stage\vendor\VB-CABLE" -Force
$hash = (Get-FileHash -LiteralPath "$stage\vendor\VB-CABLE\VBCABLE_Setup_x64.exe" -Algorithm SHA256).Hash
[System.IO.File]::WriteAllText("$root\packaging\vendor_hash.iss", "#define CableSetupSHA256 `"$hash`"`r`n")
$forbidden = @('rvc-build.json','BlackwhaleRVC-Dev.exe','rvc_ui_layout_prototype\presets.json','rvc_ui_layout_prototype\ui_state.json','rvc_ui_layout_prototype\brand\whale-curve-source.txt','rvc_ui_layout_prototype\compute.json','tests','docs\measurements','.git','before')
foreach ($path in $forbidden) { if (Test-Path -LiteralPath "$stage\$path") { throw "Private/non-release payload detected: $path" } }
$approved = Get-Content "$root\records\release-source-approved.json" -Raw | ConvertFrom-Json
foreach ($entry in $approved) {
    foreach ($base in @($source,$stage)) {
        if ((Get-FileHash -LiteralPath (Join-Path $base $entry.path) -Algorithm SHA256).Hash -ne $entry.sha256) { throw "Source/payload changed since approval: $($entry.path)" }
    }
}
& "$root\packaging\compile_installer.ps1" -Scratch $Scratch -Layout $Layout @installerOptions
