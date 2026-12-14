param([Parameter(Mandatory = $true)][string]$Runtime)
$ErrorActionPreference = 'Stop'
$path = Join-Path $Runtime 'Lib\site-packages\torch_directml\__init__.py'
$metadata = Join-Path $Runtime 'Lib\site-packages\torch_directml-0.2.5.dev240914.dist-info\METADATA'
if (-not (Test-Path -LiteralPath $metadata)) { throw 'Unsupported torch-directml version for Python 3.9 patch' }
$source = [IO.File]::ReadAllText($path)
# A staticmethod descriptor is callable only on Python 3.10+. The cp39 wheel calls
# two such descriptors while evaluating class-body default arguments. Unwrap only
# those descriptors; do not modify torch, the GPU kernel, or installed user runtimes.
$changes = @(
    @('def has_float64_support(device_id = default_device()):', 'def has_float64_support(device_id = default_device.__func__()):'),
    @('def gpu_memory(device_id = default_device(), mb_per_tile = 1):', 'def gpu_memory(device_id = default_device.__func__(), mb_per_tile = 1):')
)
foreach ($change in $changes) {
    if ($source.Contains($change[1])) { continue }
    if (-not $source.Contains($change[0])) { throw 'torch-directml source changed; review the compatibility patch' }
    $source = $source.Replace($change[0], $change[1])
}
[IO.File]::WriteAllText($path, $source, (New-Object Text.UTF8Encoding($false)))
Write-Output 'Applied the two-line torch-directml 0.2.5 Python 3.9 compatibility patch.'
