# The original embedded wizard and the automatic two-runtime downloader have
# different layouts. Artifact-only readback never grants release approval.
[CmdletBinding(DefaultParameterSetName='Embedded')]
param(
    [Parameter(ParameterSetName='Embedded')][string]$Stage,
    [string]$Installer,
    [Parameter(ParameterSetName='Automatic', Mandatory)][string]$CpuManifest,
    [Parameter(ParameterSetName='Automatic', Mandatory)][string]$CudaManifest,
    [Parameter(ParameterSetName='Automatic', Mandatory)][string]$Assets,
    [Parameter(ParameterSetName='Automatic', Mandatory)][string]$PairRecord,
    [Parameter(ParameterSetName='Automatic', Mandatory)][ValidatePattern('^[A-Fa-f0-9]{64}$')][string]$ExpectedSha256,
    [Parameter(ParameterSetName='Automatic', Mandatory)][string]$Scratch,
    [Parameter(ParameterSetName='Automatic')][string]$Repository='StudioBlackwhale/blackwhale-rvc',
    [Parameter(ParameterSetName='Automatic')][string]$Python='python.exe',
    [Parameter(ParameterSetName='Automatic')][string]$CpuStage,
    [Parameter(ParameterSetName='Automatic')][string]$CudaStage,
    [Parameter(ParameterSetName='Automatic')][switch]$ArtifactsOnly,
    [Parameter(ParameterSetName='Automatic')][switch]$AsioRedistributionConfirmed
)
$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot -Parent
$copyright='© 2026 Studio Blackwhale · MIT-licensed code'
$installerLanguages=@('en_US','ko_KR','ja_JP','zh_CN','zh_TW','es_ES','pt_BR','ru_RU','fr_FR','de_DE')

. "$PSScriptRoot\release_evidence.ps1"

function Test-StageRecords([string]$Stage,[string]$ManifestPath,[string]$EngineHash) {
    $records=Split-Path (Get-Item -LiteralPath $ManifestPath).FullName -Parent
    $stage=(Get-Item -LiteralPath $Stage).FullName
    $tests=Get-Content -LiteralPath "$records\branded-final-tests.json" -Raw -Encoding UTF8|ConvertFrom-Json
    $rules=Get-Content -LiteralPath "$records\file-rule-tests.json" -Raw -Encoding UTF8|ConvertFrom-Json
    $hostCheck=Get-Content -LiteralPath "$records\host-smoke.json" -Raw -Encoding UTF8|ConvertFrom-Json
    $ui=Get-Content -LiteralPath "$records\ui-smoke.json" -Raw -Encoding UTF8|ConvertFrom-Json
    $extraction=Get-Content -LiteralPath "$records\setup-extraction-test.json" -Raw -Encoding UTF8|ConvertFrom-Json
    $engineTests=Get-Content -LiteralPath "$records\setup-engine-tests.json" -Raw -Encoding UTF8|ConvertFrom-Json
    Assert-ReleaseEvidence $tests $rules $hostCheck $ui $extraction $engineTests $stage $EngineHash
    if(!$ui.checked_files -or @($ui.checked_files.PSObject.Properties).Count -eq 0 -or !$ui.check_scripts){throw 'UI verification hashes are missing.'}
    foreach($name in @('ui_smoke.py','ui_smoke_checks.py')){
      $expected=$ui.check_scripts.PSObject.Properties[$name].Value
      if(-not $expected -or (Get-FileHash -LiteralPath (Join-Path $PSScriptRoot $name)).Hash -ne $expected){throw "UI check script changed; rerun smoke: $name"}
    }
    foreach($entry in $ui.checked_files.PSObject.Properties){
      $target=Get-CheckedReleasePath $stage $entry.Name
      if((Get-FileHash -LiteralPath $target).Hash -ne $entry.Value){throw "UI-tested file changed: $($entry.Name)"}
    }
    $manifest=@((Get-Content -LiteralPath $ManifestPath -Raw -Encoding UTF8|ConvertFrom-Json))
    $lookup=@{}
    foreach($entry in $manifest){
      $key=$entry.path.Replace('\','/')
      if($lookup.ContainsKey($key)){throw "Duplicate payload entry: $key"}
      $lookup[$key]=$entry
    }
    $approvedCount = Assert-ReleaseSources "$root\source" $stage "$records\release-source-approved.json" $lookup
    if(@($manifest|Where-Object path -like 'runtime/*').Count -lt 100){throw 'Runtime missing.'}
    $forbidden=@($manifest|Where-Object {
      $_.path -match '(^|/)(rvc-build\.json|BlackwhaleRVC-Dev\.exe|presets\.json|compute\.json|chatterbox_options\.json|ui_state\.json|settings-restore-journal\.json)$|^(tests|\.git|before|profiles|recordings|docs/measurements|assets/weights|assets/indices)/'
    })
    if($forbidden.Count){throw 'Private content found in payload.'}
    foreach($locale in $installerLanguages){
      if(-not $lookup.ContainsKey("i18n/locale/$locale.json")){throw "Missing locale: $locale"}
    }
    $notice='COPYRIGHT-NOTICE.txt'
    if(-not $lookup.ContainsKey($notice)){throw 'Copyright notice missing from payload.'}
    $noticeHash=(Get-FileHash -LiteralPath "$root\packaging\$notice").Hash
    if($lookup[$notice].sha256 -ne $noticeHash -or (Get-FileHash -LiteralPath "$stage\$notice").Hash -ne $noticeHash){throw 'Packaged copyright notice mismatch.'}
    $wizard=Get-Content -LiteralPath "$root\packaging\installer.iss" -Raw
    if(-not $wizard.Contains('LicenseFile={#Payload}\COPYRIGHT-NOTICE.txt')){throw 'Wizard uses an outdated copyright notice.'}
    foreach($binary in @('BlackwhaleRVC.exe','start.exe')){
        if((Get-Item -LiteralPath (Join-Path $stage $binary)).VersionInfo.LegalCopyright.Trim() -cne $copyright){
            throw "Wrong copyright metadata: $binary"
        }
    }
    return [ordered]@{
        tests=$tests.run;test_skips=$tests.skipped;settings_preservation=$rules.passed
        launcher_smoke=$true;packaged_ui_smoke=$true;approved_source_files=$approvedCount
        payload_files=$manifest.Count;installer_engine_sha256=$EngineHash
        installer_cancel_rollback_tested=$engineTests.cancellation_rollback
    }
}

$automatic=$PSCmdlet.ParameterSetName -eq 'Automatic'
if(!$installer){
    if($automatic){throw 'Supply the final automatic EXE with -Installer.'}
    $installer=Join-Path $root 'release\Blackwhale-RVCv2-Client-4.0-Setup.exe'
}
$file=Get-Item -LiteralPath $installer
if($file.VersionInfo.FileVersion.Trim() -ne '4.0.0.0' -or $file.VersionInfo.LegalCopyright.Trim() -cne $copyright){
    throw 'Wrong installer version or copyright metadata.'
}
if($automatic){
    $arguments=@('-I','-B','-X','utf8',"$PSScriptRoot\online\automatic\verify_auto_setup.py",
        '--installer',$file.FullName,'--repo',$Repository,'--sha256',$ExpectedSha256,'--scratch',$Scratch,
        '--pair',$PairRecord,'--assets',$Assets,'--cpu-manifest',$CpuManifest,'--cuda-manifest',$CudaManifest)
    if($ArtifactsOnly){
        if($CpuStage -or $CudaStage){throw 'Omit stage paths for artifact-only validation.'}
    }else{
        if(!$CpuStage -or !$CudaStage){throw 'Full verification requires both prepared stages.'}
        $signature=Get-AuthenticodeSignature -LiteralPath $file.FullName
        if($signature.Status -ne 'Valid' -or !$signature.SignerCertificate){throw 'A signed automatic setup is required.'}
        $arguments += @('--cpu-stage',$CpuStage,'--cuda-stage',$CudaStage)
    }
    $json=& $Python @arguments
    if($LASTEXITCODE -ne 0){throw 'Automatic installer verification failed.'}
    $result=$json | ConvertFrom-Json
    if($result.scope -ne 'automatic-artifacts' -or $result.sha256 -ne $ExpectedSha256 -or
       !$result.variants.cpu -or !$result.variants.cuda){throw 'Missing or wrong verification result.'}
    if($ArtifactsOnly){$result | ConvertTo-Json -Depth 9;return}
    if(!$result.staged_files_checked){throw 'Stage verification missing.'}
    $checks=[ordered]@{}
    foreach($key in @('cpu','cuda')){
        if($key -eq 'cpu'){$path=$CpuManifest;$stagePath=$CpuStage}
        else{$path=$CudaManifest;$stagePath=$CudaStage}
        $verified=$result.variants.$key
        if((Get-FileHash -LiteralPath $path).Hash -ne $verified.manifest_sha256){throw "Manifest changed: $key"}
        $checks[$key]=Test-StageRecords $stagePath $path $verified.engine_sha256
    }
    $audioOptions=@()
    if($AsioRedistributionConfirmed){$audioOptions+='--asio-confirmed'}
    $null=& $Python -I -B -X utf8 "$PSScriptRoot\source_delivery.py" $file.DirectoryName --manifest $CpuManifest --manifest $CudaManifest @audioOptions
    if($LASTEXITCODE -ne 0){throw 'Missing or mismatched source attachments.'}
    if((Get-FileHash -LiteralPath $file.FullName).Hash -ne $ExpectedSha256){throw 'Installer changed.'}
    $result.scope='automatic-release'
    $result.signature_checked=$true
    $result.release_verified=$true
    $result|Add-Member -NotePropertyName checks -NotePropertyValue $checks
    $result|ConvertTo-Json -Depth 9
    return
}

if(!$Stage){$Stage=Join-Path $env:TEMP 'Blackwhale-RVC-build\stage'}
$null=& "$PSScriptRoot\verify_setup_wrapper.ps1" -Installer $file.FullName
$wrapper=Get-Content "$root\records\setup-wrapper-verification.json" -Raw -Encoding UTF8|ConvertFrom-Json
if($wrapper.passed -isnot [bool] -or !$wrapper.passed -or $wrapper.engine_bytes -le 0 -or $wrapper.engine_bytes -ge $file.Length){
    throw 'Invalid embedded setup engine.'
}
$record=Test-StageRecords $Stage "$root\records\payload-manifest.json" $wrapper.engine_sha256
$metadata=[ordered]@{
    version='4.0';build=$file.LastWriteTimeUtc.ToString('yyyyMMdd');installer=$file.FullName
    bytes=$file.Length;sha256=(Get-FileHash -LiteralPath $file.FullName).Hash
    private_settings_included=$false;actual_model_switch_listening_test=$false
    full_installer_install_uninstall_test=$false;development_user_data_isolation_implemented=$true
    installer_copyright=$copyright;copyright_notice_verified=$true
    single_window_installer=$true;scope_options=@('current_user','all_users')
    installer_languages=$installerLanguages;all_users_elevation_tested=$false
}
foreach($key in $metadata.Keys){$record[$key]=$metadata[$key]}
$record|ConvertTo-Json -Depth 5|Set-Content "$root\records\release-verification.json" -Encoding utf8
$record|ConvertTo-Json -Depth 5
