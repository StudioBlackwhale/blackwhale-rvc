# Build-time only. The installed client never uses this script or the release host.
function Get-BlackwhaleOnlineOptions {
    param([string]$Tag, [string]$Repo, [string]$Directory, [string]$DefaultParent, [string]$Stage)
    if (!$Tag -or $Tag.Length -gt 64 -or $Tag -cnotmatch '\Av?[0-9]+(?:\.[0-9]+){1,3}(?:-[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*)?\z') {
        throw 'Online setup requires a fixed release tag, for example -OnlineTag v4.0.0.'
    }
    if (!$Repo -or $Repo -cnotmatch '\A[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9_.-]{1,100}\z' -or
        $Repo.Contains('..') -or $Repo.Split('/')[0].Contains('--') -or $Repo -match '\.git$|\.$') {
        throw 'OnlineRepo must be a GitHub OWNER/REPO name.'
    }
    if (!$Directory) { $Directory = Join-Path $DefaultParent "online-$Tag" }
    $dir = [IO.Path]::GetFullPath($ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Directory)).TrimEnd('\')
    $protected = [IO.Path]::GetFullPath($Stage).TrimEnd('\')
    if ($dir -eq $protected -or $dir.StartsWith($protected + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw 'OnlineDir must be outside the staged application.'
    }
    if (Test-Path -LiteralPath $dir) { throw 'OnlineDir must be a new directory for this build.' }
    return @{ OnlineTag = $Tag; OnlineRepo = $Repo; OnlineDir = $dir }
}

function New-BlackwhaleOnlineCatalog {
    param([hashtable]$Options, [string]$Scratch, [string]$Slice, [long]$SliceBytes, [string]$SliceHash)
    $name = 'Blackwhale-RVCv2-Client-4.0-Setup-1.bin'
    if (!$Slice -or $SliceBytes -le 0 -or [IO.Path]::GetFileName($Slice) -cne $name) {
        throw 'Online setup requires the canonical Inno Setup data slice.'
    }
    # The committed packer has no network access. The full BIN is always pinned
    # separately so the per-piece hashes cannot substitute another installation.
    $python = Join-Path $Scratch 'stage\runtime\python.exe'
    if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
        $python = (Get-Command python.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
    }
    $repo = $Options.OnlineRepo
    $tag = $Options.OnlineTag
    $dir = $Options.OnlineDir
    $file = (Get-Item -LiteralPath $Slice).FullName
    & $python -I -B -X utf8 "$PSScriptRoot\pack_release.py" --repo $repo --tag $tag --part-mib 1024 --output $dir --file "setup=$file" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Preparing the online setup data failed.' }
    $manifestPath = Join-Path $dir 'catalog.json'
    $catalog = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $group = $catalog.packages[0]
    $item = $group.files[0]
    if ($catalog.version -ne 1 -or $catalog.packages.Count -ne 1 -or $group.id -cne 'setup' -or
        $group.files.Count -ne 1 -or $item.path -cne $name -or $item.size -ne $SliceBytes -or
        $item.sha256 -ne $SliceHash -or $item.extract -or $item.parts.Count -lt 1 -or $item.parts.Count -gt 999) {
        throw 'The online catalog does not match the approved installer data.'
    }
    $prefix = "https://github.com/$repo/releases/download/$tag/"
    $written = 0L
    $number = 0
    foreach ($part in $item.parts) {
        $number++
        $partName = 'bw-0001-{0:D4}-{1}.part' -f $number, $part.sha256
        if ($part.sha256 -cnotmatch '\A[0-9a-f]{64}\z' -or $part.url -cne ($prefix + $partName) -or
            $part.size -lt 1 -or $part.size -gt 1GB) { throw 'Invalid online part metadata.' }
        $asset = Get-Item -LiteralPath (Join-Path "$dir\assets" $partName)
        if ($asset.Length -ne $part.size -or ($asset.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
            (Get-FileHash -LiteralPath $asset.FullName -Algorithm SHA256).Hash -ne $part.sha256) {
            throw "Failed online setup part verification: $number"
        }
        $written += $asset.Length
    }
    if ($written -ne $SliceBytes) { throw 'Incomplete online setup data.' }
    return $manifestPath
}
