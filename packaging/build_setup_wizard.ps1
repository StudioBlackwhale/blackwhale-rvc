param(
    [string]$Scratch = (Join-Path $env:TEMP 'Blackwhale-RVC-build'),
    [string]$Engine,
    [string]$Output,
    [string]$Slice,
    [switch]$AutoUpgrade,
    [switch]$UnsignedLocal,
    [switch]$Preview,
    [string]$OnlineTag,
    [string]$OnlineDir,
    [string]$OnlineRepo = 'StudioBlackwhale/blackwhale-rvc',
    [string]$PayloadManifest
)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$source = if (Test-Path -LiteralPath "$root\source\rvc_ui_layout_prototype\app_icon_outlined.ico") { "$root\source" } else { $root }
$work = Join-Path $Scratch 'setup-wizard-build'
$online = @{}
if ($PSBoundParameters.ContainsKey('OnlineTag') -or $PSBoundParameters.ContainsKey('OnlineDir') -or $PSBoundParameters.ContainsKey('OnlineRepo')) {
    . "$PSScriptRoot\online\OnlineBuild.ps1"
    $online = Get-BlackwhaleOnlineOptions -Tag $OnlineTag -Repo $OnlineRepo -Directory $OnlineDir -DefaultParent $Scratch -Stage "$Scratch\stage"
}
$null = New-Item -ItemType Directory -Force -Path $work
# Derive the displayed minimum and preflight guard from this exact payload.
# Reserve at least 1 GiB (or 10%) for filesystem allocation, uninstall metadata
# and installation overhead. The extracted engine is accounted for separately.
$payloadBytes = [long](Get-ChildItem -LiteralPath "$Scratch\stage" -Recurse -File -Force | Measure-Object -Property Length -Sum).Sum
if ($payloadBytes -le 0) { throw 'Installer payload is empty' }
$requiredBytes = [long][Math]::Ceiling(($payloadBytes + [Math]::Max(1GB, $payloadBytes * 0.1)) / 100000000) * 100000000
$requiredGB = ($requiredBytes / 1000000000.0).ToString('0.0', [Globalization.CultureInfo]::InvariantCulture)
$sliceBytes = if ($Slice) { (Get-Item -LiteralPath $Slice).Length } else { 0L }
$tempGB = ([Math]::Ceiling(($sliceBytes + 120000000) / 100000000) / 10.0).ToString('0.0', [Globalization.CultureInfo]::InvariantCulture)
$spaceSource = Join-Path $work 'PayloadSpace.cs'
$spaceCode = 'internal static class SetupPayloadInfo { public const long SliceBytes=' + $sliceBytes + 'L; public const string TempGB="' + $tempGB + '"; public const long PayloadBytes=' + $payloadBytes + 'L; public const long RequiredBytes=' + $requiredBytes + 'L; public const string RequiredGB="' + $requiredGB + '"; }'
[IO.File]::WriteAllText($spaceSource, $spaceCode, [Text.UTF8Encoding]::new($false))
@{payload_bytes=$payloadBytes;required_bytes=$requiredBytes;display_gb=$requiredGB} | ConvertTo-Json | Set-Content -LiteralPath "$work\payload-space.json" -Encoding UTF8
$vendorHash = (Get-FileHash -LiteralPath "$Scratch\stage\vendor\VB-CABLE\VBCABLE_Setup_x64.exe" -Algorithm SHA256).Hash
[IO.File]::WriteAllText("$work\vendor.sha256", $vendorHash, [Text.Encoding]::ASCII)
# Stage only the package entries signed into the approved setup image.
$driverFolder = (Get-Item -LiteralPath "$Scratch\stage\vendor\VB-CABLE").FullName
$driverFiles = [ordered]@{}
foreach ($file in (Get-ChildItem -LiteralPath $driverFolder -Recurse -File -Force | Sort-Object FullName)) {
    if ($file.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Linked driver component' }
    $name = $file.FullName.Substring($driverFolder.Length + 1)
    $driverFiles[$name] = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash
}
if ($driverFiles['VBCABLE_Setup_x64.exe'] -ne $vendorHash) { throw 'Invalid driver inventory' }
[IO.File]::WriteAllText("$work\vendor-files.json", ($driverFiles | ConvertTo-Json -Compress), [Text.UTF8Encoding]::new($false))
$compiler = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not $Engine) {$Engine = Join-Path $Scratch 'setup-engine\Blackwhale-RVCv2-Client-4.0-Setup.exe'}
$engineHash = (Get-FileHash -LiteralPath $Engine -Algorithm SHA256).Hash
[IO.File]::WriteAllText("$work\engine.sha256", $engineHash, [Text.Encoding]::ASCII)
$extra = @()
if ($PayloadManifest -and $online.Count) {
    # Bind this exact per-flavor staged manifest to the signed online wrapper.
    # Only its SHA-256 and the build mode are embedded. Paired setup requires both.
    $manifestHash = (Get-FileHash -LiteralPath $PayloadManifest -Algorithm SHA256).Hash
    [IO.File]::WriteAllText("$work\payload-manifest.sha256", $manifestHash, [Text.Encoding]::ASCII)
    $mode = if ($AutoUpgrade -and !$Preview) { 'upgrade-4.0' } else { 'standalone' }
    [IO.File]::WriteAllText("$work\pair-mode.txt", $mode, [Text.Encoding]::ASCII)
    $extra += @("/resource:$work\payload-manifest.sha256,payload-manifest.sha256",
                "/resource:$work\pair-mode.txt,pair-mode.txt")
}
if ($online.Count -and !$Slice) { throw 'Online setup requires a data slice.' }
if ($Slice) {
    $sliceHash = (Get-FileHash -LiteralPath $Slice -Algorithm SHA256).Hash
    [IO.File]::WriteAllText("$work\slice.sha256", $sliceHash, [Text.Encoding]::ASCII)
    $extra += @('/define:SINGLE_SLICE', "/resource:$work\slice.sha256,slice.sha256")
}
if ($AutoUpgrade) { $extra += '/define:AUTO_UPGRADE' }
if ($online.Count) {
    if (!$Preview -and (!$Output -or (Test-Path -LiteralPath $Output))) { throw 'Use a new output file for online setup.' }
    $catalogPath = New-BlackwhaleOnlineCatalog -Options $online -Scratch $Scratch -Slice $Slice -SliceBytes $sliceBytes -SliceHash $sliceHash
    $extra += @('/define:ONLINE_SETUP', '/reference:System.IO.Compression.dll',
        "/resource:$catalogPath,download.json", "$PSScriptRoot\OnlineSetup.cs",
        "$PSScriptRoot\online\Catalog.cs", "$PSScriptRoot\online\Storage.cs",
        "$PSScriptRoot\online\WebTransfer.cs", "$PSScriptRoot\online\Runner.cs")
}
# The approved worker is compiled directly into the wrapper. Only the final
# overlay-bearing setup image is launched via UAC and signed by the release build.
$stub = Join-Path $work $(if ($Preview) {'SetupPreview.exe'} else {'SetupStub.exe'})
$arguments = @('/nologo','/codepage:65001','/target:winexe','/platform:x64','/optimize+',"/out:$stub",
    "/win32icon:$source\rvc_ui_layout_prototype\app_icon_outlined.ico", "/win32manifest:$PSScriptRoot\launcher.manifest",
    '/reference:System.Windows.Forms.dll','/reference:System.Drawing.dll','/reference:System.Core.dll','/reference:System.Web.Extensions.dll',
    "/resource:$work\engine.sha256,engine.sha256", "/resource:$work\vendor-files.json,vendor-files.json",
    "/resource:$source\rvc_ui_layout_prototype\app_icon.png,character.png",
    "/resource:$PSScriptRoot\assets\character-sad-v1.png,character-sad.png",
    "/resource:$source\rvc_ui_layout_prototype\app_icon_outlined.ico,app.ico",
    "/resource:$source\tools\audio_setup_messages.json,audio_setup_messages.json",
    "/resource:$PSScriptRoot\COPYRIGHT-NOTICE.txt,license.txt", "/resource:$work\vendor.sha256,vendor.sha256")
if ($Preview) {$arguments += '/define:PREVIEW'}
& $compiler @arguments @extra "$PSScriptRoot\SetupWizard.cs" "$PSScriptRoot\SetupAdmin.cs" $spaceSource
if ($LASTEXITCODE -ne 0) {throw 'Setup wizard compilation failed'}
if ($Preview) {Get-Item -LiteralPath $stub | Select-Object FullName,Length; return}
if (-not $Engine -or -not $Output) {throw 'Engine and Output are required'}
$engineFile = Get-Item -LiteralPath $Engine
if ($engineFile.Length -lt 10000) {throw 'Engine payload is invalid'}
if ([IO.Path]::GetFullPath($Output) -eq $engineFile.FullName) {throw 'Output must differ from Engine'}
$hash = $engineHash
$stream = [IO.File]::Open($Output,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
try {
    $input = [IO.File]::OpenRead($stub)
    try {$input.CopyTo($stream)} finally {$input.Dispose()}
    $offset = $stream.Position
    $input = [IO.File]::OpenRead($Engine)
    try {$input.CopyTo($stream)} finally {$input.Dispose()}
    $writer = [IO.BinaryWriter]::new($stream)
    $writer.Write([Text.Encoding]::ASCII.GetBytes('BWSETUP-PAYLOAD1'))
    $writer.Write([long]$offset); $writer.Write([long]$engineFile.Length)
    $bytes = [byte[]]::new(32)
    for ($i=0;$i -lt 32;$i++) {$bytes[$i]=[Convert]::ToByte($hash.Substring($i*2,2),16)}
    $writer.Write($bytes); $writer.Flush()
} finally {$stream.Dispose()}
Get-Item -LiteralPath $Output | Select-Object FullName,Length

