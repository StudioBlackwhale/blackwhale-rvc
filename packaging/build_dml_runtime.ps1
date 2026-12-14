# [BETA] Build the DirectML runtime (runtime-dml) next to an existing default runtime.
#
#   -Root       Folder that contains runtime\ : a release stage folder or a development checkout.
#   -RmvpeOnnx  rmvpe.onnx to copy to assets\rmvpe; required unless already staged.
#   -BaseRuntime Optional read-only reference runtime, for isolated validation builds.
#   -Force      Rebuild when runtime-dml already exists.
#
# The default runtime is copied without its torch / onnxruntime packages, then the packages in
# requirements-dml.txt are installed from PyPI (network needed). The default runtime is only read.
# The Python check below uses single quotes only: Windows PowerShell drops embedded double quotes.
param(
    [Parameter(Mandatory = $true)][string]$Root,
    [string]$RmvpeOnnx = '',
    [string]$BaseRuntime = '',
    [switch]$ValidateOnly,
    [switch]$Force
)
$ErrorActionPreference = 'Stop'
$base = [IO.Path]::GetFullPath($Root)
$source = Join-Path $base 'runtime'
if ($BaseRuntime) { $source = [IO.Path]::GetFullPath($BaseRuntime) }
$target = Join-Path $base 'runtime-dml'
$requirements = Join-Path $PSScriptRoot 'requirements-dml.txt'
if (-not (Test-Path -LiteralPath (Join-Path $source 'python39.dll'))) { throw "No bundled runtime found in $base" }
$onnx = Join-Path $base 'assets\rmvpe\rmvpe.onnx'
if ($RmvpeOnnx) {
    if (-not (Test-Path -LiteralPath $RmvpeOnnx -PathType Leaf)) { throw 'RMVPE ONNX source is missing' }
    $null = New-Item -ItemType Directory -Force -Path (Split-Path -Parent $onnx)
    if ([IO.Path]::GetFullPath($RmvpeOnnx) -ne $onnx) { Copy-Item -LiteralPath $RmvpeOnnx -Destination $onnx -Force }
}
if (-not (Test-Path -LiteralPath $onnx -PathType Leaf) -or (Get-Item -LiteralPath $onnx).Length -lt 1MB) {
    throw 'DirectML requires assets\rmvpe\rmvpe.onnx. Supply -RmvpeOnnx before building.'
}
if (-not $ValidateOnly) {
if (Test-Path -LiteralPath $target) {
    if (-not $Force) { throw 'runtime-dml already exists. Use -Force to rebuild it.' }
    if ([IO.Path]::GetDirectoryName($target) -ne $base.TrimEnd('\') -or
        ((Get-Item -LiteralPath $target).Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        $target -eq $source) { throw 'Refusing unsafe runtime-dml rebuild target' }
    Remove-Item -LiteralPath $target -Recurse -Force
}

# Leave out what the DirectML runtime replaces. Full paths, so nothing with the same name deeper down is lost.
$site = Join-Path $source 'Lib\site-packages'
$replaced = @('torch', 'torchaudio', 'torio', 'torchvision', 'torchgen', 'functorch', 'onnxruntime', 'torch_directml')
$excluded = @($replaced | ForEach-Object { Join-Path $site $_ })
$excluded += @(Get-ChildItem -LiteralPath $site -Directory | Where-Object {
        $_.Name -match '^(torch|torchaudio|torchvision|onnxruntime|onnxruntime_gpu|onnxruntime_directml|torch_directml)-[^-]+\.(dist|egg)-info$'
    } | ForEach-Object { $_.FullName })
& robocopy $source $target /E /MT:8 /R:1 /W:1 /XD $excluded __pycache__ /XF *.pyc /NJH /NJS /NFL /NDL /NP
if ($LASTEXITCODE -gt 7) { throw 'Runtime copy failed' }

$python = Join-Path $target 'python.exe'
& $python -m pip --version
if ($LASTEXITCODE -ne 0) { throw 'pip is not available in the copied runtime' }
# --no-deps: every other dependency is already in the copy at the version the app was tested with.
& $python -m pip install --no-deps --no-warn-script-location --disable-pip-version-check -r $requirements
if ($LASTEXITCODE -ne 0) { throw 'Package installation failed' }
}
$python = Join-Path $target 'python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'DirectML runtime is missing' }
& (Join-Path $PSScriptRoot 'patch_dml_python39.ps1') -Runtime $target

$check = @'
import sys, torch, torchaudio, torch_directml, onnxruntime, fairseq
from importlib.metadata import version
providers = onnxruntime.get_available_providers()
assert torch.__version__.startswith('2.4.1'), torch.__version__
assert version('torch-directml') == '0.2.5.dev240914'
assert version('onnxruntime-directml') == '1.19.2'
assert version('torchaudio') == '2.4.1'
assert version('torchvision') == '0.19.1'
assert 'DmlExecutionProvider' in providers and 'CPUExecutionProvider' in providers, providers
# Parse the mandatory model, even on a build host without a DirectML GPU.
session = onnxruntime.InferenceSession(sys.argv[1], providers=['CPUExecutionProvider'])
assert session.get_inputs() and session.get_outputs()
count = torch_directml.device_count()
print('torch', torch.__version__, '| torchaudio', torchaudio.__version__, '| onnxruntime', onnxruntime.__version__)
print('DirectML devices:', [torch_directml.device_name(i) for i in range(count)])
if count:
    device = torch_directml.device(torch_directml.default_device())
    print('smoke:', float((torch.ones(4, device=device) * 2).sum().cpu()))
'@
& $python -B -c $check $onnx
if ($LASTEXITCODE -ne 0) { throw 'The DirectML runtime failed its import check' }
& $python -B (Join-Path $PSScriptRoot 'collect_dml_licenses.py') $base
if ($LASTEXITCODE -ne 0) { throw 'DirectML wheel license collection failed' }

function Get-FolderSize([string]$Path) {
    (Get-ChildItem -LiteralPath $Path -Recurse -File -Force | Measure-Object -Property Length -Sum).Sum
}
$sizes = [ordered]@{
    runtime_bytes     = Get-FolderSize $source
    runtime_dml_bytes = Get-FolderSize $target
    rmvpe_onnx_bytes  = $(if (Test-Path -LiteralPath $onnx) { (Get-Item -LiteralPath $onnx).Length } else { 0 })
}
$sizes.added_by_directml_bytes = $sizes.runtime_dml_bytes + $sizes.rmvpe_onnx_bytes
$sizes | ConvertTo-Json
'{0:N2} GB default runtime, {1:N2} GB DirectML runtime, {2:N2} GB rmvpe.onnx' -f `
    ($sizes.runtime_bytes / 1GB), ($sizes.runtime_dml_bytes / 1GB), ($sizes.rmvpe_onnx_bytes / 1GB)
