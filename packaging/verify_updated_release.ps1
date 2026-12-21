$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot -Parent
$stage=(Join-Path $env:TEMP 'Blackwhale-RVC-build\stage')
$installer=Join-Path $root 'release\Blackwhale-RVCv2-Client-4.0-Setup.exe'
$tests=Get-Content "$root\records\branded-final-tests.json" -Raw|ConvertFrom-Json
$rules=Get-Content "$root\records\file-rule-tests.json" -Raw|ConvertFrom-Json
$hostCheck=Get-Content "$root\records\host-smoke.json" -Raw|ConvertFrom-Json
$ui=Get-Content "$root\records\ui-smoke.json" -Raw|ConvertFrom-Json
if(-not $tests.successful -or $tests.run -lt 552){throw 'Full regression tests must pass.'}
if(-not $rules.passed){throw 'Settings preservation failed.'}
if($hostCheck.child_exitcode -ne 0){throw 'Branded multiprocessing host failed.'}
if(-not $ui.success -or -not $ui.expected_title -or $ui.title -ne $ui.expected_title){throw 'Packaged UI failed.'}
if([IO.Path]::GetFullPath($ui.executable) -ne [IO.Path]::GetFullPath("$stage\BlackwhaleRVC.exe")){throw 'UI check did not use staged release.'}
if($ui.schema -ne 2 -or $ui.source_override -ne $false -or
   -not $ui.sample_models_verified -or @($ui.sample_ids).Count -eq 0){throw 'Fresh bundled-sample UI verification is required.'}
if([IO.Path]::GetFullPath($ui.source_root) -ne [IO.Path]::GetFullPath($stage)){throw 'UI check used different source files.'}
if(-not $ui.checked_files -or -not $ui.check_scripts){throw 'UI verification hashes are missing.'}
foreach($name in @('ui_smoke.py','ui_smoke_checks.py')){
  $expected=$ui.check_scripts.PSObject.Properties[$name].Value
  if(-not $expected -or (Get-FileHash -LiteralPath (Join-Path $PSScriptRoot $name)).Hash -ne $expected){throw "UI check script changed; rerun smoke: $name"}
}
foreach($entry in $ui.checked_files.PSObject.Properties){
  $target=[IO.Path]::GetFullPath((Join-Path $stage $entry.Name))
  $prefix=[IO.Path]::GetFullPath($stage).TrimEnd('\')+'\'
  if(-not $target.StartsWith($prefix,[StringComparison]::OrdinalIgnoreCase)){throw 'Unsafe UI verification path.'}
  if((Get-FileHash -LiteralPath $target).Hash -ne $entry.Value){throw "UI-tested file changed: $($entry.Name)"}
}
$approved=@(Get-Content "$root\records\release-source-approved.json" -Raw|ConvertFrom-Json)
$manifest=@(Get-Content "$root\records\payload-manifest.json" -Raw|ConvertFrom-Json)
$lookup=@{}
foreach($entry in $manifest){$lookup[$entry.path]=$entry}
foreach($entry in $approved){
  $key=$entry.path.Replace('\','/')
  if(-not $lookup.ContainsKey($key) -or $lookup[$key].sha256 -ne $entry.sha256){throw "Missing/wrong payload: $key"}
  foreach($base in @("$root\source",$stage)){
    if((Get-FileHash -LiteralPath (Join-Path $base $entry.path)).Hash -ne $entry.sha256){throw "Changed source/payload: $key"}
  }
}
if(@($manifest|Where-Object path -like 'runtime/*').Count -lt 100){throw 'Runtime missing.'}
$forbidden=@($manifest|Where-Object {
  $_.path -match '(^|/)(rvc-build\.json|BlackwhaleRVC-Dev\.exe|presets\.json|ui_state\.json|settings-restore-journal\.json)$|^(tests|\.git|before|profiles|recordings|docs/measurements|assets/weights|assets/indices)/'
})
if($forbidden.Count){throw 'Private content found in payload.'}
$installerLanguages=@('en_US','ko_KR','ja_JP','zh_CN','zh_TW','es_ES','pt_BR','ru_RU','fr_FR','de_DE')
foreach($locale in $installerLanguages){
  if(-not $lookup.ContainsKey("i18n/locale/$locale.json")){throw "Missing locale: $locale"}
}
$file=Get-Item -LiteralPath $installer
& "$PSScriptRoot\verify_setup_wrapper.ps1" -Installer $installer
if(-not $?){throw 'Setup wrapper verification failed'}
$wrapper=Get-Content "$root\records\setup-wrapper-verification.json" -Raw|ConvertFrom-Json
$extraction=Get-Content "$root\records\setup-extraction-test.json" -Raw|ConvertFrom-Json
if(-not $extraction.passed -or $extraction.sha256 -ne $wrapper.engine_sha256){throw 'Production extraction test is missing or stale'}
if($file.Length -lt 1000000000 -or $file.VersionInfo.FileVersion.Trim() -ne '4.0.0.0'){throw 'Installer size/version wrong.'}
$copyright='© 2026 Studio Blackwhale · MIT-licensed code'
foreach($binary in @($file,(Get-Item -LiteralPath "$stage\BlackwhaleRVC.exe"),(Get-Item -LiteralPath "$stage\start.exe"))){
  if($binary.VersionInfo.LegalCopyright.Trim() -cne $copyright){throw "Wrong copyright metadata: $($binary.Name)"}
}
$notice='COPYRIGHT-NOTICE.txt'
if(-not $lookup.ContainsKey($notice)){throw 'Copyright notice missing from payload.'}
$noticeHash=(Get-FileHash -LiteralPath "$root\packaging\$notice").Hash
if($lookup[$notice].sha256 -ne $noticeHash -or (Get-FileHash -LiteralPath "$stage\$notice").Hash -ne $noticeHash){throw 'Packaged copyright notice mismatch.'}
$wizard=Get-Content -LiteralPath "$root\packaging\installer.iss" -Raw
if(-not $wizard.Contains('LicenseFile={#Payload}\COPYRIGHT-NOTICE.txt')){throw 'Wizard uses an outdated copyright notice.'}
$record=[ordered]@{
  version='4.0';build=$file.LastWriteTimeUtc.ToString('yyyyMMdd');installer=$installer;bytes=$file.Length;sha256=(Get-FileHash -LiteralPath $installer).Hash
  tests=$tests.run;test_skips=$tests.skipped;settings_preservation=$rules.passed;launcher_smoke=$true;packaged_ui_smoke=$true
  approved_source_files=$approved.Count;payload_files=$manifest.Count;private_settings_included=$false
  actual_model_switch_listening_test=$false;full_installer_install_uninstall_test=$false
  development_user_data_isolation_implemented=$true
  installer_copyright=$copyright;copyright_notice_verified=$true
  single_window_installer=$true;scope_options=@('current_user','all_users');installer_languages=$installerLanguages
  installer_engine_sha256=$wrapper.engine_sha256;installer_cancel_rollback_tested=$wrapper.cancel_rolls_back;all_users_elevation_tested=$false
}
$record|ConvertTo-Json -Depth 5|Set-Content "$root\records\release-verification.json" -Encoding utf8
$record|ConvertTo-Json -Depth 5
