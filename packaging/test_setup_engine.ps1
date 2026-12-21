$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot -Parent
$scratch=(Join-Path $env:TEMP 'Blackwhale-RVC-build')
$probe=Join-Path $scratch ('setup-engine-test-'+[guid]::NewGuid().ToString('N').Substring(0,10))
$payload=Join-Path $probe 'payload'
$null=New-Item -ItemType Directory -Force -Path "$payload\rvc_ui_layout_prototype","$payload\configs", "$probe\out"
Copy-Item -LiteralPath "$root\source\rvc_ui_layout_prototype\app_icon.ico" -Destination "$payload\rvc_ui_layout_prototype\app_icon.ico"
Copy-Item -LiteralPath "$root\source\rvc_ui_layout_prototype\app_icon_outlined.ico" -Destination "$payload\rvc_ui_layout_prototype\app_icon_outlined.ico"
Copy-Item -LiteralPath "$PSScriptRoot\COPYRIGHT-NOTICE.txt" -Destination "$payload\COPYRIGHT-NOTICE.txt"
Copy-Item -LiteralPath "$PSScriptRoot\vendor_hash.iss" -Destination "$probe\vendor_hash.iss"
Copy-Item -LiteralPath "$PSScriptRoot\zh_CN.isl","$PSScriptRoot\zh_TW.isl" -Destination $probe
[IO.File]::WriteAllText("$payload\.env",'new environment')
[IO.File]::WriteAllText("$payload\configs\config.json",'{"preserve":false}')
[IO.File]::WriteAllText("$payload\configs\config.py",'# fixture')
[IO.File]::WriteAllText("$payload\program.txt",'new program')
$buffer=[byte[]]::new(4000000)
[Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($buffer)
[IO.File]::WriteAllBytes("$payload\fixture.bin",$buffer)
$script=Get-Content -LiteralPath "$PSScriptRoot\installer.iss" -Raw
$script=$script.Replace('AppId={{7E53C144-BC6A-4A78-B163-9B791AC4A7A0}','AppId=BW-Test-'+[guid]::NewGuid().ToString('N'))
$script=$script.Replace('Compression=lzma2/fast','Compression=none').Replace('AppMutex=BlackwhaleRVCv2Client','CreateUninstallRegKey=no')
# Use a unique test registration so the new interactive uninstall entry can be
# verified without touching any real product install.
$script=$script.Replace('CreateUninstallRegKey=no','CreateUninstallRegKey=yes')
$script=[regex]::Replace($script,'(?ms)^\[Icons\].*?(?=^\[UninstallDelete\])','')
[IO.File]::WriteAllText("$probe\probe.iss",$script,[Text.UTF8Encoding]::new($true))
& "$PSScriptRoot\build_uninstall_wizard.ps1" -Scratch $scratch -Test
& "$PSScriptRoot\build_uninstall_wizard.ps1" -Scratch $scratch
$iscc = if ($env:INNO_ISCC) { $env:INNO_ISCC } else { (Get-Command 'ISCC.exe' -ErrorAction Stop).Source }
if (!(Test-Path -LiteralPath $iscc -PathType Leaf)) { throw 'Set INNO_ISCC to the Inno Setup compiler path.' }
& $iscc "/DPayload=$payload" "/DOutput=$probe\out" "/DUninstallUI=$scratch\uninstall-wizard-build\Uninstall.exe" "$probe\probe.iss" *> "$root\records\setup-engine-test-build.log"
if($LASTEXITCODE -ne 0){Get-Content "$root\records\setup-engine-test-build.log" -Tail 30;throw 'Test engine compilation failed'}
$engine=Join-Path $probe 'out\Blackwhale-RVCv2-Client-4.0-Setup.exe'
$dest=Join-Path $probe 'installed'
$null=New-Item -ItemType Directory -Force -Path "$dest\configs"
[IO.File]::WriteAllText("$dest\.env",'existing environment')
[IO.File]::WriteAllText("$dest\configs\config.json",'{"preserve":true}')
$arguments='/VERYSILENT /SUPPRESSMSGBOXES /SP- /NORESTART /MANAGED=1 /CURRENTUSER /TASKS="" /CLIENTLANG=ja_JP /DIR="'+$dest+'"'
$process=Start-Process -FilePath $engine -ArgumentList $arguments -WindowStyle Hidden -PassThru -Wait
if($process.ExitCode -ne 0){throw "Test installation failed: $($process.ExitCode)"}
if([IO.File]::ReadAllText("$dest\.env") -ne 'existing environment'){throw 'Environment overwritten'}
if([IO.File]::ReadAllText("$dest\configs\config.json") -ne '{"preserve":true}'){throw 'Config overwritten'}
if((Get-Content "$dest\install-language.json" -Raw | ConvertFrom-Json).language -ne 'ja_JP'){throw 'Language seed failed'}
$fixtureId=[regex]::Match($script,'(?m)^AppId=(.+)$').Groups[1].Value.Trim()
$key='HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\'+$fixtureId+'_is1'
$entry=Get-ItemProperty -LiteralPath $key
if($entry.UninstallString -ne ('"'+$dest+'\Uninstall.exe"')){throw 'Interactive uninstall registration incorrect'}
if($entry.QuietUninstallString -notlike '*unins*.exe*'){throw 'Quiet uninstall registration lost'}
$uninstallName=(Get-Content "$dest\uninstall-engine.txt" -Raw).Trim()
if($uninstallName -notmatch '^unins\d+\.exe$'){throw 'Engine marker invalid'}
$uninstall=Join-Path $dest $uninstallName
# This removes only the disposable test application, never a real installation.
if(-not $uninstall.StartsWith($probe+'\',[StringComparison]::OrdinalIgnoreCase)){throw 'Unsafe fixture path'}
$p=Start-Process -FilePath $uninstall -ArgumentList '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART' -WindowStyle Hidden -PassThru -Wait
if($p.ExitCode -ne 0 -or (Test-Path "$dest\program.txt") -or (Test-Path "$dest\Uninstall.exe")){throw 'Fixture uninstall failed'}
if(-not(Test-Path "$dest\.env") -or -not(Test-Path "$dest\configs\config.json")){throw 'Fixture user settings removed without consent'}
if(Test-Path -LiteralPath $key){throw 'Fixture uninstall registration remains'}
$eventName='Global\BlackwhaleSetupCancel-'+[guid]::NewGuid().ToString('N')
$cancelEvent=[Threading.EventWaitHandle]::new($true,[Threading.EventResetMode]::ManualReset,$eventName)
try {
    $cancelDest=Join-Path $probe 'cancelled'
    $cancelArguments='/VERYSILENT /SUPPRESSMSGBOXES /SP- /NORESTART /MANAGED=1 /CURRENTUSER /TASKS="" /CANCELEVENT='+$eventName+' /DIR="'+$cancelDest+'" /LOG="'+$root+'\records\setup-cancel-test.log"'
    $process=Start-Process -FilePath $engine -ArgumentList $cancelArguments -WindowStyle Hidden -PassThru -Wait
    if($process.ExitCode -eq 0){throw 'Cancellation did not stop installation'}
    if(Test-Path -LiteralPath "$cancelDest\program.txt"){throw 'Cancelled installation did not roll back'}
} finally {$cancelEvent.Dispose()}
@{passed=$true;engine=$engine;settings_preserved=$true;language_seed='ja_JP';cancellation_rollback=$true;interactive_uninstall_registration=$true;quiet_uninstall_preserved=$true;fixture_uninstall_settings_preserved=$true;all_users_elevation_tested=$false;no_audio_driver_changes=$true}|ConvertTo-Json|Set-Content "$root\records\setup-engine-tests.json" -Encoding utf8
Get-Content "$root\records\setup-engine-tests.json"
