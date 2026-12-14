$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$scratch = (Join-Path $env:TEMP 'Blackwhale-RVC-build')
$probe = Join-Path $scratch ('file-rules-' + [guid]::NewGuid().ToString('N').Substring(0,8))
$payload = Join-Path $probe 'payload'
$dest = Join-Path $probe 'installed'
foreach ($dir in @($payload,$dest)) { $null = New-Item -ItemType Directory -Force -Path "$dir\configs\inuse\v2" }
$preserved = @('.env','configs\config.json','configs\inuse\config.json','configs\inuse\v2\48k.json')
foreach ($name in $preserved) {
    [IO.File]::WriteAllText("$payload\$name", 'new default')
    [IO.File]::WriteAllText("$dest\$name", 'old value to preserve')
}
[IO.File]::WriteAllText("$payload\configs\config.py", 'new code')
[IO.File]::WriteAllText("$payload\program.txt", 'new program')
$source = Get-Content -LiteralPath "$root\packaging\installer.iss" -Raw
$files = [regex]::Match($source, '(?ms)^\[Files\]\r?\n(.*?)^\[').Groups[1].Value
if (-not $files) { throw 'Installer file rules were not found.' }
$header = @"
[Setup]
AppName=Blackwhale File Rule Test
AppVersion=1
DefaultDirName=$dest
PrivilegesRequired=lowest
Uninstallable=no
CreateUninstallRegKey=no
OutputDir=$probe
OutputBaseFilename=probe
DisableProgramGroupPage=yes
Compression=none
[Files]
"@
[IO.File]::WriteAllText("$probe\probe.iss", $header + "`r`n" + $files, [Text.UTF8Encoding]::new($true))
$iscc = if ($env:INNO_ISCC) { $env:INNO_ISCC } else { (Get-Command 'ISCC.exe' -ErrorAction Stop).Source }
if (!(Test-Path -LiteralPath $iscc -PathType Leaf)) { throw 'Set INNO_ISCC to the Inno Setup compiler path.' }
& $iscc "/DPayload=$payload" "$probe\probe.iss" *> "$root\records\file-rule-build.log"
if ($LASTEXITCODE -ne 0) { throw 'File rule probe compilation failed.' }
$args = '/VERYSILENT /SUPPRESSMSGBOXES /SP- /NORESTART /DIR="' + $dest + '" /LOG="' + $root + '\records\file-rule-install.log"'
$process = Start-Process -FilePath "$probe\probe.exe" -ArgumentList $args -WindowStyle Hidden -PassThru -Wait
if ($process.ExitCode -ne 0) { throw 'File rule probe installation failed.' }
foreach ($name in $preserved) { if ([IO.File]::ReadAllText("$dest\$name") -ne 'old value to preserve') { throw "Preservation failed: $name" } }
if ([IO.File]::ReadAllText("$dest\configs\config.py") -ne 'new code') { throw 'Configuration code was not installed.' }
if ([IO.File]::ReadAllText("$dest\program.txt") -ne 'new program') { throw 'Application file was not installed.' }
@{passed=$true;preserved=$preserved;program_files_installed=$true;script_rules_from='packaging/installer.iss'} | ConvertTo-Json | Set-Content "$root\records\file-rule-tests.json" -Encoding utf8
Get-Content "$root\records\file-rule-tests.json"
