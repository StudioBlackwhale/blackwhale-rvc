# Test results are JSON data. Never use PowerShell string truthiness for them.
function Test-ReleaseInteger($Value) {
    return ($Value -is [int] -or $Value -is [long])
}

function Assert-ReleaseRegression($Tests) {
    # unittest counts skipped tests in testsRun. The existing minimum is
    # for tests that actually ran, and a skipped-only run is not evidence.
    if (!(Test-ReleaseInteger $Tests.run) -or !(Test-ReleaseInteger $Tests.skipped) -or
        $Tests.skipped -lt 0 -or $Tests.skipped -gt $Tests.run -or
        ($Tests.run - $Tests.skipped) -lt 552 -or
        $Tests.successful -isnot [bool] -or !$Tests.successful) {
        throw 'The full branded-host regression suite must pass before packaging.'
    }
    foreach ($key in @('errors','failures')) {
        $value = $Tests.$key
        if (!(Test-ReleaseInteger $value) -or $value -ne 0) {
            throw "Missing or failing regression result: $key"
        }
    }
    if ($Tests.pattern -isnot [string] -or $Tests.pattern -cne 'test*.py' -or
        ($null -ne $Tests.failure_details -and
         ($Tests.failure_details -isnot [array] -or $Tests.failure_details.Count -ne 0))) {
        throw 'A missing, partial or inconsistent regression run cannot verify the full release.'
    }
}

function Assert-ReleaseEvidence($Tests, $Rules, $HostCheck, $Ui, $Extraction, $EngineTests,
                                [string]$Stage, [string]$EngineHash) {
    Assert-ReleaseRegression $Tests
    foreach ($field in @($Rules.passed, $Rules.program_files_installed,
                         $Ui.success, $Ui.sample_models_verified, $Extraction.passed,
                         $EngineTests.passed, $EngineTests.settings_preserved,
                         $EngineTests.cancellation_rollback)) {
        if ($field -isnot [bool] -or !$field) {
            throw 'Missing or failed settings, UI, extraction or rollback check.'
        }
    }
    if (!(Test-ReleaseInteger $HostCheck.child_exitcode) -or $HostCheck.child_exitcode -ne 0 -or
        !(Test-ReleaseInteger $HostCheck.child.calculation) -or $HostCheck.child.calculation -ne 4950) {
        throw 'Branded multiprocessing host failed.'
    }
    $binary = [IO.Path]::GetFullPath((Join-Path $Stage 'BlackwhaleRVC.exe'))
    foreach ($path in @($HostCheck.executable, $HostCheck.child.executable, $Ui.executable)) {
        if ($path -isnot [string] -or !$path -or [IO.Path]::GetFullPath($path) -ne $binary) {
            throw 'The host or UI test did not use the staged release.'
        }
    }
    if ($Ui.expected_title -isnot [string] -or !$Ui.expected_title -or
        $Ui.title -isnot [string] -or $Ui.title -cne $Ui.expected_title -or
        !(Test-ReleaseInteger $Ui.schema) -or $Ui.schema -ne 2 -or
        $Ui.source_override -isnot [bool] -or $Ui.source_override -or
        $Ui.sample_ids -isnot [array] -or $Ui.sample_ids.Count -eq 0 -or
        $Ui.source_root -isnot [string] -or !$Ui.source_root -or
        [IO.Path]::GetFullPath($Ui.source_root) -ne [IO.Path]::GetFullPath($Stage)) {
        throw 'Fresh bundled-sample UI verification is required.'
    }
    $seen = @{}
    foreach ($id in $Ui.sample_ids) {
        if ($id -isnot [string] -or [string]::IsNullOrWhiteSpace($id) -or $seen.ContainsKey($id)) {
            throw 'Invalid or duplicate bundled sample ID.'
        }
        $seen[$id] = $true
    }
    if ($EngineHash -notmatch '^[A-Fa-f0-9]{64}$' -or $Extraction.sha256 -isnot [string] -or
        $Extraction.sha256 -ne $EngineHash) {
        throw 'Production extraction test is missing or stale.'
    }
}

function Get-CheckedReleasePath([string]$Base, [string]$Name) {
    $prefix=[IO.Path]::GetFullPath($Base).TrimEnd('\')+'\'
    if(!$Name -or [IO.Path]::IsPathRooted($Name) -or $Name.Contains(':') -or
       ($Name -split '[/\\]' | Where-Object {$_ -in @('.', '..')})){throw 'Unsafe recorded path.'}
    $target=[IO.Path]::GetFullPath((Join-Path $Base $Name))
    if(!$target.StartsWith($prefix,[StringComparison]::OrdinalIgnoreCase)){throw 'Unsafe recorded path.'}
    return $target
}

function Assert-ReleaseSources([string]$Source, [string]$Stage, [string]$Record, [hashtable]$Manifest) {
    # Every file copied from these application directories is reviewed. The
    # model, runtime, generated launchers and vendor files have separate checks.
    # Windows PowerShell 5.1 emits an array as one pipeline object. Resolve the
    # JSON expression before collecting rows on both Windows PowerShell and PS7.
    $approved = @((Get-Content -LiteralPath $Record -Raw -Encoding UTF8 | ConvertFrom-Json))
    if (!$approved.Count) { throw 'No approved source files.' }
    $index = @{}
    foreach ($entry in $approved) {
        if ($entry.path -isnot [string] -or $entry.sha256 -isnot [string] -or
            $entry.sha256 -notmatch '^[A-Fa-f0-9]{64}$') { throw 'Malformed source approval.' }
        $key = $entry.path.Replace('\','/')
        if ($index.ContainsKey($key)) { throw "Duplicate approved source: $key" }
        $index[$key] = $entry.sha256
        if ($null -ne $Manifest -and (!$Manifest.ContainsKey($key) -or $Manifest[$key].sha256 -ne $entry.sha256)) {
            throw "Missing/wrong payload: $key"
        }
        foreach ($base in @($Source, $Stage)) {
            $target = Get-CheckedReleasePath $base $key
            if (!(Test-Path -LiteralPath $target -PathType Leaf) -or
                (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -ne $entry.sha256) {
                throw "Changed source/payload: $key"
            }
        }
    }
    foreach ($required in @('.env','LICENSE')) {
        if (!$index.ContainsKey($required)) { throw "Unapproved release file: $required" }
    }
    $prefix = [IO.Path]::GetFullPath($Stage).TrimEnd('\')+'\'
    foreach ($dir in @('configs','i18n','infer','rvc_ui_layout_prototype','licenses','tools')) {
        $files = @(Get-ChildItem -LiteralPath (Join-Path $prefix $dir) -Force -Recurse -File -ErrorAction Stop)
        if (!$files.Count) { throw "Missing application directory: $dir" }
        foreach ($file in $files) {
            $key = $file.FullName.Substring($prefix.Length).Replace('\','/')
            if (!$index.ContainsKey($key)) { throw "Unapproved release file: $key" }
        }
    }
    return $index.Count
}
