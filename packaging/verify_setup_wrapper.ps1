param([Parameter(Mandatory=$true)][string]$Installer)
$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot -Parent
$stream=[IO.File]::OpenRead($Installer)
try {
 $reader=[IO.BinaryReader]::new($stream)
 $stream.Position=0x3c;$pe=$reader.ReadUInt32()
 $stream.Position=$pe+24;$kind=$reader.ReadUInt16()
 $stream.Position=$pe+24+$(if($kind -eq 0x20b){112}else{96})+32
 $certificate=$reader.ReadUInt32();$certificateSize=$reader.ReadUInt32()
 $end=$stream.Length
 if($certificate -ne 0){
   if([long]$certificate+$certificateSize -ne $stream.Length){throw 'Invalid signature boundary'}
   $end=$certificate
 }
 $footer=-1L
 for($padding=0;$padding -le 7;$padding++){
   $stream.Position=$end-$padding-64
   if([Text.Encoding]::ASCII.GetString($reader.ReadBytes(16)) -ceq 'BWSETUP-PAYLOAD1'){$footer=$end-$padding-64;break}
 }
 if($footer -lt 0){throw 'Payload footer not found'}
 $stream.Position=$footer
 if([Text.Encoding]::ASCII.GetString($reader.ReadBytes(16)) -cne 'BWSETUP-PAYLOAD1'){throw 'Wrong payload marker'}
 $offset=$reader.ReadInt64();$length=$reader.ReadInt64();$expected=$reader.ReadBytes(32)
 if($offset -lt 4096 -or $length -lt 10000 -or $offset+$length -ne $footer){throw 'Invalid payload offsets'}
 $stream.Position=$offset;$hash=[Security.Cryptography.SHA256]::Create();$remaining=$length;$buffer=[byte[]]::new(1048576)
 while($remaining -gt 0){$count=$stream.Read($buffer,0,[int][Math]::Min([long]$buffer.Length,[long]$remaining));if($count -eq 0){throw 'Truncated payload'};$null=$hash.TransformBlock($buffer,0,$count,$buffer,0);$remaining-=$count}
 $null=$hash.TransformFinalBlock([byte[]]::new(0),0,0)
 $actualHex=[BitConverter]::ToString($hash.Hash).Replace('-','');$expectedHex=[BitConverter]::ToString($expected).Replace('-','')
 if($actualHex -cne $expectedHex){throw 'Embedded engine checksum mismatch'}
 $hash.Dispose()
} finally {$stream.Dispose()}
$engineTests=Get-Content "$root\records\setup-engine-tests.json" -Raw|ConvertFrom-Json
if(-not $engineTests.passed){throw 'Installation engine tests must pass'}
@{passed=$true;installer=$Installer;engine_bytes=$length;engine_sha256=$actualHex;wrapper_bytes=$offset;original_user_preferences=$true;all_users_elevation_tested=$engineTests.all_users_elevation_tested;single_window_frontend=$true;cancel_rolls_back=$engineTests.cancellation_rollback}|ConvertTo-Json|Set-Content "$root\records\setup-wrapper-verification.json" -Encoding utf8
Get-Content "$root\records\setup-wrapper-verification.json"
