# Disposable Windows test account only. Pass the two Inno engines, not the UI wrappers.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$OldEngine,
    [Parameter(Mandatory=$true)][string]$NewEngine,
    [Parameter(Mandatory=$true)][string]$OldManifest,
    [Parameter(Mandatory=$true)][string]$NewManifest,
    [Parameter(Mandatory=$true)][string]$OldDisplayVersion,
    [Parameter(Mandatory=$true)][string]$NewDisplayVersion,
    [Parameter(Mandatory=$true)][version]$NewFileVersion,
    [Parameter(Mandatory=$true)][string]$VerifierPython,
    [Parameter(Mandatory=$true)][ValidateSet('unified')][string]$Layout,
    [Parameter(Mandatory=$true)][string]$Scratch,
    [Parameter(Mandatory=$true)][string]$ReportRoot,
    [switch]$CheckInputsOnly,
    [switch]$EnableUpgradeTrial,
    [switch]$RecoverUpgradeTrial
)
$ErrorActionPreference='Stop'
$previous = (Get-Item -LiteralPath $OldEngine -ErrorAction Stop).FullName
$candidate = (Get-Item -LiteralPath $NewEngine -ErrorAction Stop).FullName
$OldManifest=(Get-Item -LiteralPath $OldManifest).FullName
$NewManifest=(Get-Item -LiteralPath $NewManifest).FullName
$VerifierPython=(Get-Item -LiteralPath $VerifierPython).FullName
if ($previous -eq $candidate -or $OldManifest -eq $NewManifest) { throw 'Select independent baseline and candidate inputs' }
if ($OldDisplayVersion -eq $NewDisplayVersion) { throw 'Select a distinct upgrade version' }
foreach ($file in @($previous,$candidate,$OldManifest,$NewManifest,$VerifierPython)) {
    if (!(Test-Path -LiteralPath $file -PathType Leaf)) {throw "Missing input $file"}
}
if (![IO.Path]::IsPathRooted($Scratch) -or ![IO.Path]::IsPathRooted($ReportRoot)) {throw 'Use absolute test and report paths'}
$Scratch=[IO.Path]::GetFullPath($Scratch).TrimEnd('\')
$ReportRoot=[IO.Path]::GetFullPath($ReportRoot).TrimEnd('\')
if ($Scratch -eq $ReportRoot -or $ReportRoot.StartsWith($Scratch+'\',[StringComparison]::OrdinalIgnoreCase) -or $Scratch.StartsWith($ReportRoot+'\',[StringComparison]::OrdinalIgnoreCase)) { throw 'Use independent test and report directories' }
foreach ($dir in @($Scratch,$ReportRoot)) {
    if (!$RecoverUpgradeTrial -and (Test-Path -LiteralPath $dir)) {throw "Choose a new, unused test directory: $dir"}
}
$install=Join-Path $Scratch 'upgrade-smoke'
$uninstallPath='Software\Microsoft\Windows\CurrentVersion\Uninstall\{7E53C144-BC6A-4A78-B163-9B791AC4A7A0}_is1'
$key='HKCU:\'+$uninstallPath
if ($EnableUpgradeTrial) {
    if ($OldDisplayVersion -ne '3.1.3' -or $NewDisplayVersion -ne '4.0' -or $Layout -ne 'unified' -or
        $NewFileVersion -ne [version]'4.0.0.0' -or
        (Get-FileHash -LiteralPath $OldManifest).Hash -ne '5AE194ECF9379F347FF545B03376B22C0A6A26CB5A19277ABD8E3FCB92E5B5CD') {
        throw 'Wrong upgrade trial inputs'
    }
}
$trialTokenPath=$install+'.smoke-token'
$trialReceipt=Join-Path $ReportRoot 'upgrade-trial.json'
function Get-BlackwhaleSmokeInputs {
    [ordered]@{
        old_manifest=(Get-FileHash -LiteralPath $OldManifest).Hash
        current_manifest=(Get-FileHash -LiteralPath $NewManifest).Hash
        python=(Get-FileHash -LiteralPath $VerifierPython).Hash
        verifier=(Get-FileHash -LiteralPath "$PSScriptRoot\verify_installed.py").Hash
        migration=(Get-FileHash -LiteralPath "$PSScriptRoot\upgrade_migration.py").Hash
    }
}
function Assert-BlackwhaleSmokeRegistration {
    $registered=Get-ItemProperty -LiteralPath $key
    if ($registered.DisplayVersion -notin @('3.1.3','4.0') -or
        [IO.Path]::GetFullPath($registered.InstallLocation.TrimEnd('\')) -ne $install) {
        throw 'Cannot match the disposable installation registration. Keep both trees.'
    }
    return $registered.DisplayVersion
}
if ($RecoverUpgradeTrial) {
    # Explicit recovery never invokes an installer or an uninstaller. The
    # original executable can be absent if Inno stopped between its file moves.
    if (!$EnableUpgradeTrial -or $CheckInputsOnly) { throw 'Recovery requires the original upgrade trial inputs' }
    $journal="$install.upgrade-4.0\state.json"
    foreach ($path in @($Scratch,$install,$ReportRoot,$trialTokenPath,$trialReceipt,$journal,"$install.upgrade-4.0")) {
        if ((Get-Item -LiteralPath $path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Recovery path must not be redirected'
        }
    }
    $receipt=Get-Content -LiteralPath $trialReceipt -Raw -Encoding utf8 | ConvertFrom-Json
    $token=[IO.File]::ReadAllText($trialTokenPath)
    if ($token -cnotmatch '^[a-f0-9]{32}$' -or $receipt.token -cne $token -or $receipt.install -ne $install -or
        (Split-Path -Leaf $install) -ne 'upgrade-smoke') { throw 'Not an authorized smoke directory' }
    $inputs=Get-BlackwhaleSmokeInputs
    foreach ($name in $inputs.Keys) {
        if ($receipt.inputs.$name -ne $inputs[$name]) { throw "Recovery input changed: $name" }
    }
    foreach ($file in @($OldEngine,$NewEngine,$VerifierPython,$PSScriptRoot,$OldManifest,$NewManifest)) {
        if ($file.StartsWith($install+'\',[StringComparison]::OrdinalIgnoreCase) -or
            $file.StartsWith($install+'.upgrade-4.0\',[StringComparison]::OrdinalIgnoreCase)) { throw 'Use independent recovery tools' }
    }
    $version=Assert-BlackwhaleSmokeRegistration
    $state=Get-Content -LiteralPath $journal -Raw -Encoding utf8 | ConvertFrom-Json
    if ($state.root -ne $install -or $state.old -ne $inputs.old_manifest -or $state.new -ne $inputs.current_manifest) {
        throw 'Unexpected trial journal'
    }
    $running=Get-CimInstance Win32_Process | Where-Object {
        ($_.ExecutablePath -and $_.ExecutablePath.StartsWith($install+'\',[StringComparison]::OrdinalIgnoreCase)) -or
        $_.ExecutablePath -eq $NewEngine -or $_.ExecutablePath -eq $OldEngine -or
        ($_.CommandLine -and $_.CommandLine.IndexOf($install+'\',[StringComparison]::OrdinalIgnoreCase) -ge 0)
    }
    if ($running) { throw 'Wait for the installer, client and any previous recovery worker to exit' }
    $step=[guid]::NewGuid().ToString('N')
    $record=Join-Path $ReportRoot ('recovery-'+$step)
    if ($version -eq '4.0') {
        if ($state.phase -notin @('prepared','committed')) {throw '4.0 requires a prepared or committed transaction'}
        & $VerifierPython -I -S -B -X utf8 "$PSScriptRoot\verify_installed.py" $install $NewManifest "$record.json" "$install.upgrade-4.0\preserved.json" --previous-manifest $OldManifest --layout unified *> "$record-verify.log"
        if ($LASTEXITCODE) { throw 'Incomplete 4.0 files. Do not restore 3.1.3 while 4.0 is registered.' }
        $action='commit'
        $expected='committed'
    } else {
        if ($state.phase -notin @('preparing','prepared','rolling_back','rolled_back')) {throw 'Unsafe 3.1.3 transaction state'}
        $action='rollback'
        $expected='rolled_back'
    }
    if ((Assert-BlackwhaleSmokeRegistration) -ne $version) { throw 'Registration changed. Keep both trees.' }
    & $VerifierPython -I -S -B -X utf8 "$PSScriptRoot\upgrade_migration.py" $action --root $install --previous-manifest $OldManifest --manifest $NewManifest *> "$record-$action.log"
    if ($LASTEXITCODE) { throw 'Recovery failed. Keep both trees and inspect the private recovery log.' }
    if ((Assert-BlackwhaleSmokeRegistration) -ne $version -or
        (Get-Content -LiteralPath $journal -Raw -Encoding utf8 | ConvertFrom-Json).phase -ne $expected) {
        throw 'Recovery did not reach the expected final state'
    }
    [ordered]@{mode='recovery';version=$version;phase=$expected;executed_setup=$false} | ConvertTo-Json
    return
}
if ($CheckInputsOnly) {
    [ordered]@{mode='inputs-only';trial=[bool]$EnableUpgradeTrial;previous=$OldDisplayVersion;candidate=$NewDisplayVersion;layout=$Layout;install=$install;installed=$false} | ConvertTo-Json
    return
}
foreach ($location in @($key,('HKLM:\'+$uninstallPath),'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\{7E53C144-BC6A-4A78-B163-9B791AC4A7A0}_is1')) {
    if (Test-Path -LiteralPath $location) {throw 'Existing registered installation must not be replaced by test'}
}
# Use only an unused disposable account. The installer writes this same known folder.
$local=[Environment]::GetFolderPath('LocalApplicationData')
if (!$local -or !(Test-Path -LiteralPath $local -PathType Container)) {throw 'Missing profile folder'}
$data=Join-Path $local 'NewRVCv2 Realtime Client'
if (Test-Path -LiteralPath $data) {throw 'Existing profile must never be used by the upgrade test'}
foreach ($path in @($Scratch,$ReportRoot)) {
    if ($path -eq $data -or $path.StartsWith($data+'\',[StringComparison]::OrdinalIgnoreCase)) {
        throw 'Keep the test and report outside the profile'
    }
}
function Assert-BlackwhaleTestProfile {
    $pointer=Join-Path $install 'user-data-location.txt'
    if ([IO.File]::ReadAllText($pointer).Trim() -ne $data) { throw 'Unexpected installer profile path' }
    foreach ($path in @($data,$pointer,"$data\ui_state.json")) {
        if ((Get-Item -LiteralPath $path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Unexpected profile redirection'
        }
    }
    if ([IO.File]::ReadAllText("$data\ui_state.json") -ne $stateBefore) { throw 'User settings changed' }
}
$null=New-Item -ItemType Directory -Path $Scratch,$ReportRoot
if ($EnableUpgradeTrial) {
    # Only the new smoke report directory receives this ACL. Keep diagnostics
    # local to the disposable account, never in the installed app or payload.
    $acl=Get-Acl -LiteralPath $ReportRoot
    $acl.SetAccessRuleProtection($true,$false)
    $user=[Security.Principal.WindowsIdentity]::GetCurrent().User
    $access=[Security.AccessControl.FileSystemAccessRule]::new($user,'FullControl','ContainerInherit,ObjectInherit','None','Allow')
    $acl.AddAccessRule($access)
    Set-Acl -LiteralPath $ReportRoot -AclObject $acl
    $trialToken=[guid]::NewGuid().ToString('N')
    $inputs=Get-BlackwhaleSmokeInputs
}
$env:TEMP=Join-Path $Scratch 'installer-temp'
$env:TMP=$env:TEMP
New-Item -ItemType Directory -Force -Path $env:TEMP,"$install\configs\inuse" | Out-Null
New-Item -ItemType Directory -Path $data | Out-Null
[IO.File]::WriteAllText("$install\.env",'# user setting keep')
[IO.File]::WriteAllText("$install\configs\inuse\config.json",'{"pitch":17}')
[IO.File]::WriteAllText("$data\ui_state.json",'{"pitch":17,"preset":"user model"}')
$stateBefore=[IO.File]::ReadAllText("$data\ui_state.json")
[IO.File]::WriteAllText("$install\user-model.pth",'user model preserve')
[IO.File]::WriteAllText("$install\user-model.index",'index preserve')
$fixture=[ordered]@{}
foreach ($rel in @('.env','configs\inuse\config.json','user-model.pth','user-model.index')) {
    $fixture[$rel]=(Get-FileHash -LiteralPath "$install\$rel" -Algorithm SHA256).Hash.ToLowerInvariant()
}
$fixture | ConvertTo-Json | Set-Content -LiteralPath "$ReportRoot\preserved.json" -Encoding utf8
foreach ($entry in @(@($previous,'previous-install',$OldDisplayVersion),@($candidate,'candidate-upgrade',$NewDisplayVersion))) {
    $arguments='/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP- /CURRENTUSER /TASKS="!vbcable,!cablealias,!desktopicon" /NOICONS /LANG=korean /DIR="'+$install+'" /LOG="'+$ReportRoot+'\'+$entry[1]+'.log"'
    if ($EnableUpgradeTrial -and $entry[1] -eq 'candidate-upgrade') {
        if ((Assert-BlackwhaleSmokeRegistration) -ne '3.1.3') { throw 'Unexpected initial registration' }
        $trialToken | Out-File -LiteralPath $trialTokenPath -Encoding ascii -NoNewline -NoClobber
        [ordered]@{token=$trialToken; install=$install; inputs=$inputs} | ConvertTo-Json -Depth 4 |
            Out-File -LiteralPath $trialReceipt -Encoding utf8 -NoClobber
        $arguments+=' /BWUPGRADETRIAL=1 /BWSMOKETOKEN='+$trialToken
    }
    $proc=Start-Process -FilePath $entry[0] -ArgumentList $arguments -WindowStyle Hidden -Wait -PassThru
    if ($EnableUpgradeTrial -and $entry[1] -eq 'candidate-upgrade') {
        $audit=@(Get-Content -LiteralPath "$ReportRoot\candidate-upgrade.log" -Encoding utf8 |
            Where-Object { $_ -match 'BW-AUDIT ' } | ForEach-Object { $_ -replace '^.*?BW-AUDIT ','' })
        if ($audit.Count) {
            $audit | Out-File -LiteralPath "$ReportRoot\embedded-installed.json" -Encoding utf8 -NoClobber
        }
    }
    if ($proc.ExitCode -ne 0) { throw ('Install failed: '+$entry[1]+' code '+$proc.ExitCode) }
    $registered=Get-ItemProperty -LiteralPath $key
    if ($registered.DisplayVersion -ne $entry[2]) { throw ('Registration version mismatch: '+$entry[1]) }
    if ([IO.Path]::GetFullPath($registered.InstallLocation.TrimEnd('\')) -ne $install) { throw 'Unexpected registered test location' }
    foreach ($rel in $fixture.Keys) {
        if ((Get-FileHash -LiteralPath "$install\$rel" -Algorithm SHA256).Hash -ne $fixture[$rel]) {throw "User file changed: $rel"}
    }
    Assert-BlackwhaleTestProfile
    if ($entry[1] -eq 'previous-install') {
        $manifest=Get-Content -LiteralPath $OldManifest -Raw -Encoding utf8 | ConvertFrom-Json
        $oldExe=@($manifest | Where-Object { $_.path -eq 'BlackwhaleRVC.exe' })
        if ($oldExe.Count -ne 1 -or (Get-FileHash -LiteralPath "$install\BlackwhaleRVC.exe").Hash -ne $oldExe[0].sha256) {throw 'Wrong baseline executable'}
    }
}
if ([version](Get-Item -LiteralPath "$install\BlackwhaleRVC.exe").VersionInfo.FileVersion -ne $NewFileVersion) { throw 'Wrong executable version' }
if ($EnableUpgradeTrial) {
    $record=Get-Content -LiteralPath "$install.upgrade-4.0\state.json" -Raw -Encoding utf8 | ConvertFrom-Json
    if ($record.phase -ne 'committed') { throw 'Migration did not complete' }
    foreach ($runtime in 'runtime','runtime-dml') {
        if (!(Test-Path -LiteralPath "$install.upgrade-4.0\previous\$runtime\python39.dll" -PathType Leaf)) {
            throw 'Missing previous Python in the backup'
        }
    }
}
# Never automatically remove an unexpected executable, stale package or conflicting model.
& $VerifierPython -I -B "$PSScriptRoot\verify_installed.py" $install $NewManifest "$ReportRoot\installed.json" "$ReportRoot\preserved.json" --previous-manifest $OldManifest --layout $Layout
if ($LASTEXITCODE -ne 0) {throw 'Upgrade audit failed. Test installation retained for inspection.'}
# Check the installer's original pointer again before any cleanup.
Assert-BlackwhaleTestProfile
New-Item -ItemType Directory -Force -Path "$data\logs","$data\backups" | Out-Null
[IO.File]::WriteAllText("$data\logs\installer-20261217-120000.log",'test')
[IO.File]::WriteAllText("$data\backups\cable-names-20261217-120000-a0b1c2d3.json",'{}')
$probe=Start-Process -FilePath "$install\BlackwhaleRVC.exe" -ArgumentList '-c "import os,sys; assert sys.dont_write_bytecode; sys.path.insert(0,os.getcwd()); from rvc_ui_layout_prototype import app_environment"' -Wait -PassThru -WindowStyle Hidden
if ($probe.ExitCode -ne 0) { throw 'Launcher does not suppress bytecode' }
$registered=(Get-ItemProperty $key).InstallLocation.TrimEnd('\')
if ([IO.Path]::GetFullPath($registered) -ne [IO.Path]::GetFullPath($install)) { throw 'Uninstall target mismatch' }
Assert-BlackwhaleTestProfile
$arguments='/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLEANUSERDATA /LOG="'+$ReportRoot+'\clean-uninstall.log"'
$proc=Start-Process -FilePath "$install\unins000.exe" -ArgumentList $arguments -WindowStyle Hidden -Wait -PassThru
if ($proc.ExitCode -ne 0) { throw "Clean uninstall failed: $($proc.ExitCode)" }
if (Test-Path "$install\BlackwhaleRVC.exe") { throw 'Application remained' }
if (Test-Path $data) { throw 'User settings remained' }
if (Test-Path "$install\.env") { throw 'Environment file remained' }
if (Test-Path "$install\configs\inuse\config.json") { throw 'Config remained' }
if (Test-Path "$install\rvc_ui_layout_prototype\__pycache__\app_environment.cpython-314.pyc") { throw 'Cache remained' }
if ([IO.File]::ReadAllText("$install\user-model.pth") -ne 'user model preserve') { throw 'User model was removed' }
if (Test-Path $key) { throw 'Uninstall registration remained' }
if ([IO.File]::ReadAllText("$install\user-model.index") -ne 'index preserve') { throw 'User index was removed' }
[ordered]@{
    upgraded_from=$OldDisplayVersion
    upgraded_to=$NewDisplayVersion
    settings_preserved_during_upgrade=$true
    clean_uninstall=$true
    user_model_preserved=$true
    user_index_preserved=$true
    driver_tasks_requested=$false
    remaining_files=@(Get-ChildItem -LiteralPath $install -Recurse -File | ForEach-Object { $_.FullName.Substring($install.Length+1) })
} | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath "$ReportRoot\upgrade-clean-smoke.json" -Encoding utf8
Get-Content -LiteralPath "$ReportRoot\upgrade-clean-smoke.json"
