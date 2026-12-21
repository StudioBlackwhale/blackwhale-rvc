# Two signed online installers, one signed application for end users.
# This script never publishes, uploads, or runs the input installation programs.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$CpuWrapper,
    [Parameter(Mandatory)][string]$CpuManifest,
    [Parameter(Mandatory)][string]$CpuAssets,
    [Parameter(Mandatory)][string]$CudaWrapper,
    [Parameter(Mandatory)][string]$CudaManifest,
    [Parameter(Mandatory)][string]$CudaAssets,
    [Parameter(Mandatory)][string]$Scratch,
    [Parameter(Mandatory)][string]$Output,
    [string]$Repository='StudioBlackwhale/blackwhale-rvc',
    [string]$Python='python.exe',
    [switch]$AsioRedistributionConfirmed,
    [switch]$UnsignedLocal
)
$ErrorActionPreference='Stop'
$root=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\..'))
$sign=Join-Path $root 'sign.ps1'
if(!$UnsignedLocal -and !(Test-Path -LiteralPath $sign -PathType Leaf)){throw 'Use the prepared release workspace with the existing signing step.'}
$job=Join-Path (Get-Item -LiteralPath $Scratch).FullName ('selector-'+[guid]::NewGuid().ToString('N'))
$target=[IO.Path]::GetFullPath($Output)
if($UnsignedLocal -and !$target.StartsWith(([IO.DirectoryInfo]$Scratch).FullName.TrimEnd('\')+'\',[StringComparison]::OrdinalIgnoreCase)){
    throw 'Unsigned validation output must stay under Scratch.'
}
if([IO.Path]::GetExtension($target) -ine '.exe' -or (Test-Path -LiteralPath $target)){throw 'Choose a new setup EXE path.'}
function Read-VerifiedSetupSignature([string]$Path){
    $signature=Get-AuthenticodeSignature -LiteralPath $Path
    if($signature.Status -ne 'Valid' -or !$signature.SignerCertificate){throw "An approved signing certificate is required for $Path"}
    return $signature.SignerCertificate.Thumbprint
}
$cpuHash=(Get-FileHash -LiteralPath $CpuWrapper -Algorithm SHA256).Hash
$cudaHash=(Get-FileHash -LiteralPath $CudaWrapper -Algorithm SHA256).Hash
if($cpuHash -eq $cudaHash){throw 'The CPU and CUDA installers must be different files.'}
if(!$UnsignedLocal){
    $signer=Read-VerifiedSetupSignature $CpuWrapper
    if($signer -ne (Read-VerifiedSetupSignature $CudaWrapper)){
        throw 'The CPU and CUDA installers must be signed by the same release certificate.'
    }
}
$arguments=@('-I','-B','-X','utf8',"$PSScriptRoot\join_setup.py",'--work',$job,'--repo',$Repository,
    '--cpu-wrapper',$CpuWrapper,'--cpu-manifest',$CpuManifest,'--cpu-assets',$CpuAssets,'--cpu-sha256',$cpuHash,
    '--cuda-wrapper',$CudaWrapper,'--cuda-manifest',$CudaManifest,'--cuda-assets',$CudaAssets,'--cuda-sha256',$cudaHash)
& $Python @arguments
if($LASTEXITCODE -ne 0){throw 'Could not combine the verified installer inputs.'}
$wrapper=Join-Path $job 'Setup.exe'
if(!$UnsignedLocal){
    # The same folder is uploaded with the verified segments. Never copy local profiles.
    $delivery = [IO.Path]::GetDirectoryName($target)
    $audioOptions = @()
    if ($AsioRedistributionConfirmed) { $audioOptions += '--asio-confirmed' }
    & $Python -I -B -X utf8 "$root\packaging\source_delivery.py" $delivery --manifest $CpuManifest --manifest $CudaManifest @audioOptions
    if($LASTEXITCODE -ne 0){throw 'Missing or mismatched source attachments beside the public setup.'}
}
if(!$UnsignedLocal){
    & $sign -File $wrapper
    if((Read-VerifiedSetupSignature $wrapper) -ne $signer){throw 'The combined setup must use the approved signing certificate.'}
}
[IO.File]::Copy($wrapper,$target,$false)
if((Get-FileHash -LiteralPath $wrapper).Hash -ne (Get-FileHash -LiteralPath $target).Hash){throw 'Setup output verification failed.'}
Get-FileHash -LiteralPath $target -Algorithm SHA256
Write-Output "Local build record: $job\pair.json"
