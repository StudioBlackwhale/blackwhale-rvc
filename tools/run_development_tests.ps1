param([string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot))
$ErrorActionPreference='Stop'
$root=[IO.Path]::GetFullPath($ProjectRoot)
$profile=Get-Content -LiteralPath "$root\rvc-build.json" -Raw|ConvertFrom-Json
if($profile.channel -ne 'development' -or $profile.version -ne 1){throw 'A development profile is required.'}
$id=(Get-Date -Format 'yyyyMMdd-HHmmss')+'-'+[guid]::NewGuid().ToString('N').Substring(0,8)
$scratch=Join-Path $profile.cache_root ('validation\'+$id)
$source=Join-Path $scratch 'source'
$reports=Join-Path (Split-Path $profile.data_root -Parent) 'test-reports'
New-Item -ItemType Directory -Path $source,$reports -Force|Out-Null
foreach($folder in @('rvc_ui_layout_prototype','configs','infer','i18n','tests','tools','licenses')){
  robocopy "$root\$folder" "$source\$folder" /E /R:1 /W:1 /XD fonts __pycache__ /XF *.pyc *.log *.bak presets.json ui_state.json /NJH /NJS /NFL /NDL /NP|Out-Null
  if($LASTEXITCODE -gt 7){throw "Test source copy failed: $folder"}
}
robocopy "$root\docs\measurements" "$source\docs\measurements" *.json /S /R:1 /W:1 /NJH /NJS /NFL /NDL /NP|Out-Null
if($LASTEXITCODE -gt 7){throw 'Measurement fixture copy failed.'}
foreach($name in @('LICENSE','COPYRIGHT-NOTICE.txt')){
  Copy-Item -LiteralPath "$root\$name" -Destination "$source\$name"
}
New-Item -ItemType Directory -Path "$source\packaging" -Force|Out-Null
# packaging\ is not copied as a whole: the license notice (settings info tab) and the release UI checks used by tests.
foreach($name in @('COPYRIGHT-NOTICE.txt','ui_smoke_checks.py')){
  Copy-Item -LiteralPath "$root\packaging\$name" -Destination "$source\packaging\$name"
}
foreach($folder in @('runtime','assets','rvc_ui_layout_prototype\fonts')){
  New-Item -ItemType Junction -Path "$source\$folder" -Target "$root\$folder"|Out-Null
}
Copy-Item -LiteralPath "$root\.env" -Destination "$source\.env"
$report=Join-Path $reports ($id+'.json')
$log=Join-Path $reports ($id+'.log')
# Windows PowerShell 5.1 turns redirected native stderr into error records; with 'Stop' the first
# unittest progress line would abort the whole run. The exit code below still decides the result.
$ErrorActionPreference='Continue'
& "$root\runtime\python.exe" -B "$source\tools\run_isolated_tests.py" --root $source --scratch "$scratch\state" --report $report *> $log
$code=$LASTEXITCODE
if(Test-Path -LiteralPath $report){Get-Content -LiteralPath $report}
Write-Output "Log: $log"
exit $code
