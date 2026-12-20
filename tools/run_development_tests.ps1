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
# Supply just the missing bundled weights. Keep the checkout's own manifest and terms.
if($fixtures -ne $root){
  $samples='rvc_ui_layout_prototype\samples'
  robocopy "$fixtures\$samples" "$source\$samples" *.pth /S /XJ /XC /XN /XO /R:1 /W:1 /NJH /NJS /NFL /NDL /NP|Out-Null
  if($LASTEXITCODE -gt 7){throw 'Sample fixture copy failed.'}
}
robocopy "$root\docs\measurements" "$source\docs\measurements" *.json /S /XJ /R:1 /W:1 /NJH /NJS /NFL /NDL /NP|Out-Null
if($LASTEXITCODE -gt 7){throw 'Measurement fixture copy failed.'}
foreach($name in @('LICENSE','COPYRIGHT-NOTICE.txt')){
  Copy-Item -LiteralPath "$root\$name" -Destination "$source\$name"
}
New-Item -ItemType Directory -Path "$source\packaging\addon" -Force|Out-Null
foreach($name in @('COPYRIGHT-NOTICE.txt','ui_smoke_checks.py','Launcher.cs',
                   'payload_manifest.py','verify_dpdfnet_runtime.py','runtime-pins.json',
                   'verify_installed.py','verify_runtime_origin.py','runtime-314.lock',
                   'runtime-314-chatterbox.lock','chatterbox-weights.json','stage_native.py','native-components.json',
                   'upgrade_migration.py','build_upgrade_inputs.py','build_setup_archive.py',
                   'installer.iss','SetupAdmin.cs','SetupWizard.cs','addon\prepare_addon.py','addon\addon.iss',
                   'deduplicate_runtime.py','unify_vendored.py')){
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
