param(
  [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
  [string]$RuntimeRoot,
  [string]$AssetRoot,
  [string]$FixtureRoot,
  [string]$ScratchRoot,
  [string]$ReportRoot,
  [string]$Pattern = 'test*.py'
)
$ErrorActionPreference='Stop'
$root=(Get-Item -LiteralPath $ProjectRoot).FullName
# A source-only checkout has no local profile. Never guess paths to installed runtimes.
if(-not ($ScratchRoot -and $ReportRoot -and $RuntimeRoot)){
  $profile=Get-Content -LiteralPath "$root\rvc-build.json" -Raw -Encoding UTF8|ConvertFrom-Json
  if($profile.channel -ne 'development' -or $profile.version -ne 1){throw 'A development profile is required.'}
  if(-not $ScratchRoot){$ScratchRoot=Join-Path $profile.cache_root 'validation'}
  if(-not $ReportRoot){$ReportRoot=Join-Path (Split-Path $profile.data_root -Parent) 'test-reports'}
  if(-not $RuntimeRoot){$RuntimeRoot=Join-Path $root 'runtime'}
}
if(-not $FixtureRoot){$FixtureRoot=$root}
if(-not $AssetRoot){$AssetRoot=Join-Path $FixtureRoot 'assets'}
$runtime=(Get-Item -LiteralPath $RuntimeRoot).FullName
$assets=(Get-Item -LiteralPath $AssetRoot).FullName
$fixtures=(Get-Item -LiteralPath $FixtureRoot).FullName
$python=(Get-Item -LiteralPath "$runtime\python.exe").FullName
$id=(Get-Date -Format 'yyyyMMdd-HHmmss')+'-'+[guid]::NewGuid().ToString('N').Substring(0,8)
$scratch=(New-Item -ItemType Directory -Path (Join-Path $ScratchRoot $id) -Force).FullName
$source=Join-Path $scratch 'source'
$reports=(New-Item -ItemType Directory -Path $ReportRoot -Force).FullName
New-Item -ItemType Directory -Path $source|Out-Null
foreach($folder in @('rvc_ui_layout_prototype','configs','infer','i18n','tests','tools','licenses')){
  robocopy "$root\$folder" "$source\$folder" /E /XJ /R:1 /W:1 /XD fonts __pycache__ /XF *.pyc *.log *.bak presets.json ui_state.json /NJH /NJS /NFL /NDL /NP|Out-Null
  if($LASTEXITCODE -gt 7){throw "Test source copy failed: $folder"}
}
robocopy "$root\docs\measurements" "$source\docs\measurements" *.json /S /XJ /R:1 /W:1 /NJH /NJS /NFL /NDL /NP|Out-Null
if($LASTEXITCODE -gt 7){throw 'Measurement fixture copy failed.'}
# Supply omitted test data only in the temporary copy. Preserve the
# checkout's own files, including its public measurement and sample list.
if($fixtures -ne $root){
  $ui='rvc_ui_layout_prototype'
  foreach($group in @(
    @{path=$ui; files=@('app_icon*.png','app_icon*.ico')},
    @{path="$ui\brand"; files=@('*.png')},
    @{path="$ui\samples\tsukuyomi"; files=@('*.pth','icon.png','*.txt')},
    @{path='docs\measurements\personal_pitch_phase1_1'; files=@(
      'live_profile_enable_mme.json','mme_dpdfnet_disabled_30min.json',
      'mme_dpdfnet_enabled_30min.json','wasapi_44100_dpdfnet_disabled_30min.json',
      'wasapi_44100_dpdfnet_enabled_audio_duration_30min.json')}
  )){
    $relative=$group.path
    if(!(Test-Path -LiteralPath "$fixtures\$relative" -PathType Container)){continue}
    $patterns=$group.files
    robocopy "$fixtures\$relative" "$source\$relative" @patterns /XJ /XC /XN /XO /R:1 /W:1 /NJH /NJS /NFL /NDL /NP|Out-Null
    if($LASTEXITCODE -gt 7){throw "Fixture copy failed for $relative"}
  }
}
foreach($name in @('LICENSE','COPYRIGHT-NOTICE.txt','build_package.ps1','environment-observed.txt')){
  Copy-Item -LiteralPath "$root\$name" -Destination "$source\$name"
}
New-Item -ItemType Directory -Path "$source\packaging\addon" -Force|Out-Null
New-Item -ItemType Directory -Path "$source\packaging\online\automatic" -Force|Out-Null
foreach($name in @('COPYRIGHT-NOTICE.txt','ui_smoke_checks.py','Launcher.cs','LauncherText.cs',
                   'payload_manifest.py','verify_dpdfnet_runtime.py','runtime-pins.json',
                   'verify_installed.py','verify_runtime_origin.py','runtime-314.lock',
                   'runtime-314-chatterbox.lock','chatterbox-weights.json','chatterbox-japanese.json','stage_native.py','native-components.json',
                   'upgrade_migration.py','legacy-releases.json','build_upgrade_inputs.py','build_setup_archive.py',
                   'installer.iss','zh_CN.isl','zh_TW.isl','SetupAdmin.cs','SetupWizard.cs','UninstallWizard.cs',
                   'OnlineSetup.cs','online\Catalog.cs','online\Runner.cs','online\Storage.cs',
                   'online\WebTransfer.cs','online\OnlineBuild.ps1','online\pack_release.py',
                   'build_setup_wizard.ps1','build_launcher.ps1','compile_installer.ps1',
                   'install-notice.txt','README-KO.txt','stage_notices.py','addon\prepare_addon.py','addon\addon.iss',
                   'deduplicate_runtime.py','unify_vendored.py',
                   'trim_cuda_runtime.py','prepare_qt_runtime.py','verify_reviewed_runtime.py','reviewed-runtime.json',
                   'runtime-314-cpu.lock','runtime-314-chatterbox-cpu.lock','prepare_cpu_torch.py',
                   'prepare_msvc_runtime.py','msvc-runtime.json','prepare_faiss_runtime.py','prepare_numba.py',
                   'online\automatic\join_setup.py','online\automatic\verify_auto_setup.py',
                   'online\automatic\ReadFacts.cs','online\automatic\SetupDisplay.cs',
                   'online\automatic\build_auto_setup.ps1','verify_updated_release.ps1','release_evidence.ps1',
                   'source_delivery.py','verify_source_archive.py','check_portaudio.py','prepare_stage_cli.py')){
  Copy-Item -LiteralPath "$root\packaging\$name" -Destination "$source\packaging\$name"
}
New-Item -ItemType Junction -Path "$source\runtime" -Target $runtime|Out-Null
New-Item -ItemType Junction -Path "$source\assets" -Target $assets|Out-Null
New-Item -ItemType Junction -Path "$source\rvc_ui_layout_prototype\fonts" -Target "$root\rvc_ui_layout_prototype\fonts"|Out-Null
Copy-Item -LiteralPath "$fixtures\.env" -Destination "$source\.env"
$report=Join-Path $reports ($id+'.json')
$log=Join-Path $reports ($id+'.log')
# Windows PowerShell 5.1 turns redirected native stderr into error records; with 'Stop' the first
# unittest progress line would abort the whole run. The exit code below still decides the result.
$ErrorActionPreference='Continue'
& $python -I -B "$source\tools\run_isolated_tests.py" --root $source --scratch "$scratch\state" --report $report --runtime-root $runtime --asset-root $assets --pattern $Pattern *> $log
$code=$LASTEXITCODE
if(-not (Test-Path -LiteralPath $report)){
  Write-Warning "Test runner did not produce a report. See $log"
  if($code -eq 0){$code=1}
}else{Get-Content -LiteralPath $report -Encoding UTF8}
Write-Output "Log: $log"
exit $code
