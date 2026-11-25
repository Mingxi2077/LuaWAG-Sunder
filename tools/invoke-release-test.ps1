function Invoke-ReleaseTest {
    param(
        [string]$PackageDir,
        [string]$Fixture,
        [hashtable]$Assets = @{},
        [ValidatePattern('^[a-z0-9_-]+\.json$')]
        [string[]]$ControlSnapshots = @(),
        [string]$ProbeExe,
        [switch]$EnableFocusPause
    )

    $package = (Resolve-Path -LiteralPath $PackageDir).ProviderPath
    $engine = Get-Item -LiteralPath (Join-Path $package "LuaWAG.exe")
    $version = $engine.VersionInfo.ProductVersion
    $sourceExe = if ($ProbeExe) { (Resolve-Path -LiteralPath $ProbeExe).ProviderPath } else { $engine.FullName }
    $runName = "luawag-test-" + [guid]::NewGuid().ToString("N")
    $runDir = (New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) $runName)).FullName
    $dirs = @("Luminosa", "Luminosa/WagLib", "Luminosa/Lumi", "Luminosa/Lumi/Basic", "Luminosa/Project")
    $project = Join-Path $runDir "Luminosa/Project"
    $exe = Join-Path $runDir "LuaWAG.exe"
    $main = Join-Path $project "main.lua"
    $log = Join-Path $runDir "engine.log"
    $files = [Collections.Generic.List[string]]::new()
    $files.AddRange([string[]]@($exe, $main, $log, (Join-Path $runDir "engine.full.log")))
    $snapshots = @{}
    if ($ControlSnapshots.Count -gt 0) {
        $dirs += "debug"
        $files.AddRange([string[]]@((Join-Path $runDir "debug/command.txt"),
            (Join-Path $runDir "debug/state.json"), (Join-Path $runDir "debug/state.json.tmp"),
            (Join-Path $runDir "debug/reload_status.json.tmp")))
        foreach ($name in $ControlSnapshots) {
            $snapshots[$name] = Join-Path $runDir "debug/$name"
            $files.Add($snapshots[$name])
        }
    }

    try {
        foreach ($dir in $dirs) {
            $null = New-Item -ItemType Directory -Path (Join-Path $runDir $dir)
        }
        foreach ($group in @(
            @{ Dir = "."; Filter = "*.dll" }
            @{ Dir = "Luminosa/WagLib"; Filter = "*.lua" }
            @{ Dir = "Luminosa/Lumi/Basic"; Filter = "*.lua" }
        )) {
            $from = Join-Path $package $group.Dir
            $to = Join-Path $runDir $group.Dir
            foreach ($item in Get-ChildItem -LiteralPath $from -File -Filter $group.Filter) {
                $dest = Join-Path $to $item.Name
                $files.Add($dest)
                Copy-Item -LiteralPath $item.FullName -Destination $dest
            }
        }
        Copy-Item -LiteralPath $sourceExe -Destination $exe
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot "../tests/$Fixture") -Destination $main
        foreach ($name in $Assets.Keys) {
            $dest = Join-Path $project $name
            $files.Add($dest)
            [IO.File]::WriteAllBytes($dest, $Assets[$name])
        }

        $start = [Diagnostics.ProcessStartInfo]::new()
        $start.FileName = $exe
        $start.WorkingDirectory = $runDir
        $start.Arguments = "--non-interactive"
        if (-not $EnableFocusPause) { $start.Arguments += " --no-focus-pause" }
        if ($snapshots.Count -gt 0) { $start.Arguments += " --control=debug" }
        $start.UseShellExecute = $false
        $start.CreateNoWindow = $true
        $process = [Diagnostics.Process]::Start($start)
        try {
            $timedOut = -not $process.WaitForExit(30000)
            if ($timedOut) {
                $process.Kill()
                $process.WaitForExit()
            }
            $exitCode = $process.ExitCode
        } finally {
            $process.Dispose()
        }

        $lines = @(if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log -Encoding UTF8 })
        if ($timedOut -or $exitCode -ne 0 -or ($lines -cmatch '^\[L[34]\]') -or $lines.Count -eq 0) {
            $firstErrors = @($lines -cmatch '^\[L[234]\]' | Select-Object -First 8)
            $tail = ($firstErrors + @($lines | Select-Object -Last 15)) -join "`n"
            throw "LuaWAG $version did not complete $Fixture (exit=$exitCode, timeout=$timedOut).`n$tail"
        }
        $debugFiles = @{}
        foreach ($name in $snapshots.Keys) {
            if ([IO.File]::Exists($snapshots[$name])) {
                $debugFiles[$name] = [IO.File]::ReadAllText($snapshots[$name])
            }
        }
        [pscustomobject]@{ Version = $version; ExitCode = $exitCode; Lines = $lines; DebugFiles = $debugFiles }
    } finally {
        foreach ($file in $files) {
            if ([IO.File]::Exists($file)) { [IO.File]::Delete($file) }
        }
        for ($i = $dirs.Count - 1; $i -ge 0; $i--) {
            $dir = Join-Path $runDir $dirs[$i]
            if ([IO.Directory]::Exists($dir)) { [IO.Directory]::Delete($dir) }
        }
        [IO.Directory]::Delete($runDir)
    }
}
