function Invoke-ReleaseTest {
    param(
        [string]$PackageDir,
        [string]$Fixture,
        [hashtable]$Assets = @{},
        [ValidatePattern('^[a-z0-9_-]+\.json$')]
        [string[]]$ControlSnapshots = @(),
        [string]$ProbeExe,
        [switch]$EnableFocusPause,
        [switch]$ExplicitRoot,
        [switch]$OmitLumi,
        [switch]$NativeReload
    )

    $package = (Resolve-Path -LiteralPath $PackageDir).ProviderPath
    $engine = Get-Item -LiteralPath (Join-Path $package "LuaWAG.exe")
    $version = $engine.VersionInfo.ProductVersion
    $sourceExe = if ($ProbeExe) { (Resolve-Path -LiteralPath $ProbeExe).ProviderPath } else { $engine.FullName }
    $runName = "luawag-test-" + [guid]::NewGuid().ToString("N")
    $runDir = (New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) $runName)).FullName
    $dirs = @("Luminosa", "Luminosa/WagLib")
    if (-not $OmitLumi) { $dirs += @("Luminosa/Lumi", "Luminosa/Lumi/Basic") }
    if (-not $NativeReload) { $dirs += "Luminosa/Project" }
    $project = Join-Path $runDir "Luminosa/Project"
    $exe = Join-Path $runDir "LuaWAG.exe"
    $main = Join-Path $project "main.lua"
    $log = Join-Path $runDir "engine.log"
    $files = [Collections.Generic.List[string]]::new()
    $files.AddRange([string[]]@($exe, $main, $log, (Join-Path $runDir "engine.full.log")))
    $perf = Join-Path $runDir 'debug/perf_log.jsonl'
    if ($NativeReload) {
        $files.AddRange([string[]]@($perf, (Join-Path $runDir 'debug/session.json'),
            (Join-Path $runDir 'debug/errors.jsonl'), (Join-Path $runDir 'debug/pool_log.jsonl')))
    }
    $assetDirs = [Collections.Generic.List[string]]::new()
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
            if ($OmitLumi -and $group.Dir -eq 'Luminosa/Lumi/Basic') { continue }
            $from = Join-Path $package $group.Dir
            $to = Join-Path $runDir $group.Dir
            foreach ($item in Get-ChildItem -LiteralPath $from -File -Filter $group.Filter) {
                $dest = Join-Path $to $item.Name
                $files.Add($dest)
                Copy-Item -LiteralPath $item.FullName -Destination $dest
            }
        }
        Copy-Item -LiteralPath $sourceExe -Destination $exe
        if (-not $NativeReload) {
            Copy-Item -LiteralPath (Join-Path $PSScriptRoot "../tests/$Fixture") -Destination $main
        }
        foreach ($name in $Assets.Keys) {
            $dest = [IO.Path]::GetFullPath((Join-Path $project $name))
            if (-not $dest.StartsWith("$runDir\", [StringComparison]::OrdinalIgnoreCase)) {
                throw "Asset escapes the test root: $name"
            }
            $parent = [IO.Path]::GetDirectoryName($dest)
            while (-not [IO.Directory]::Exists($parent)) {
                $assetDirs.Add($parent)
                $parent = [IO.Path]::GetDirectoryName($parent)
            }
            [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($dest))
            $files.Add($dest)
            [IO.File]::WriteAllBytes($dest, $Assets[$name])
        }

        $start = [Diagnostics.ProcessStartInfo]::new()
        $start.FileName = $exe
        $start.WorkingDirectory = $runDir
        $start.Arguments = "--non-interactive"
        if (-not $EnableFocusPause) { $start.Arguments += " --no-focus-pause" }
        if ($NativeReload) { $start.Arguments += " --diagnostics" }
        if ($snapshots.Count -gt 0) { $start.Arguments += " --control=debug" }
        if ($ExplicitRoot) {
            $start.WorkingDirectory = Join-Path $runDir "debug"
            $start.Arguments = $start.Arguments.Replace(' --control=debug', " `"--control=$runDir/debug`"")
            $start.Arguments += " `"--root=$runDir`""
        }
        $start.UseShellExecute = $false
        $start.CreateNoWindow = $true
        $start.RedirectStandardError = $true
        $process = [Diagnostics.Process]::Start($start)
        $stderr = $process.StandardError.ReadToEndAsync()
        $controlError = $null
        try {
            if ($NativeReload) {
                $deadline = [Diagnostics.Stopwatch]::StartNew()
                while (-not ([IO.File]::Exists($perf) -and (Get-Item -LiteralPath $perf).Length -gt 0)) {
                    if ($process.HasExited -or $deadline.Elapsed.TotalSeconds -gt 10) { throw "Native control did not start." }
                    Start-Sleep -Milliseconds 20
                }
                [IO.File]::WriteAllText((Join-Path $runDir 'debug/command.txt'), "reload scripts`n")
                # Do not open reload_status.json while the player atomically replaces it.
                # The first completion may belong to the frame already in flight; the next
                # frame consumes the command, and a third proves the loop kept advancing.
                # Both native fixtures check the actual committed snapshot after exit.
                for ($cycle = 0; $cycle -lt 3; ++$cycle) {
                    $before = (Get-Item -LiteralPath $perf).Length
                    while ((Get-Item -LiteralPath $perf).Length -le $before) {
                        if ($process.HasExited -or $deadline.Elapsed.TotalSeconds -gt 10) {
                            throw "No completed frames after native reload command."
                        }
                        Start-Sleep -Milliseconds 20
                    }
                }
                $process.Refresh()
                if (-not $process.CloseMainWindow()) { throw "Could not close native test window." }
            }
            $timedOut = -not $process.WaitForExit(30000)
            $cpuMs = $process.TotalProcessorTime.TotalMilliseconds
            $logBytes = if ([IO.File]::Exists($log)) { (Get-Item -LiteralPath $log).Length } else { -1 }
            if ($timedOut) {
                $process.Kill()
                $process.WaitForExit()
            }
            $exitCode = $process.ExitCode
            $stderrText = $stderr.GetAwaiter().GetResult()
        } catch {
            $controlError = $_.Exception.Message
            if ($NativeReload) {
                $perfBytes = if ([IO.File]::Exists($perf)) { (Get-Item -LiteralPath $perf).Length } else { -1 }
                $sessionExists = [IO.File]::Exists((Join-Path $runDir 'debug/session.json'))
                $controlError += " Frame diagnostics bytes=$perfBytes; session exists=$sessionExists."
            }
            $timedOut = -not $process.HasExited
            $cpuMs = $process.TotalProcessorTime.TotalMilliseconds
            $logBytes = if ([IO.File]::Exists($log)) { (Get-Item -LiteralPath $log).Length } else { -1 }
            if (-not $process.HasExited) { $process.Kill(); $process.WaitForExit() }
            $exitCode = $process.ExitCode
            $stderrText = $stderr.GetAwaiter().GetResult()
        } finally {
            if (-not $process.HasExited) {
                $process.Kill()
                $process.WaitForExit()
            }
            $process.Dispose()
        }

        $lines = @(if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log -Encoding UTF8 })
        if ($controlError -or $timedOut -or $exitCode -ne 0 -or ($lines -cmatch '^\[L[34]\]') -or $lines.Count -eq 0) {
            $firstErrors = @($lines -cmatch '^\[L[234]\]' | Select-Object -First 8)
            $tail = ($firstErrors + @($lines | Select-Object -Last 15)) -join "`n"
            $fullLog = Join-Path $runDir 'engine.full.log'
            $fullTail = if ([IO.File]::Exists($fullLog)) { (Get-Content -LiteralPath $fullLog -Encoding UTF8 -Tail 15) -join "`n" } else { '<absent>' }
            throw "LuaWAG $version did not complete $Fixture (exit=$exitCode, timeout=$timedOut, cpu_ms=$cpuMs, log_bytes=$logBytes). $controlError`n$tail`nFull log:`n$fullTail`nStderr:`n$stderrText"
        }
        $debugFiles = @{}
        foreach ($name in $snapshots.Keys) {
            if ([IO.File]::Exists($snapshots[$name])) {
                $debugFiles[$name] = [IO.File]::ReadAllText($snapshots[$name])
            }
        }
        if ($stderrText.Length -gt 0) { Write-Host "Engine stderr ($Fixture):`n$stderrText" }
        [pscustomobject]@{ Version = $version; ExitCode = $exitCode; Lines = $lines; DebugFiles = $debugFiles; Stderr = $stderrText }
    } finally {
        foreach ($file in $files) {
            if ([IO.File]::Exists($file)) { [IO.File]::Delete($file) }
        }
        foreach ($dir in ($assetDirs | Sort-Object Length -Descending)) { [IO.Directory]::Delete($dir) }
        for ($i = $dirs.Count - 1; $i -ge 0; $i--) {
            $dir = Join-Path $runDir $dirs[$i]
            if ([IO.Directory]::Exists($dir)) { [IO.Directory]::Delete($dir) }
        }
        [IO.Directory]::Delete($runDir)
    }
}
