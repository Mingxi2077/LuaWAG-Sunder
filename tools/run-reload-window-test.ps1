param(
    [Parameter(Mandatory = $true)]
    [string]$PackageDir,
    [string]$InjectorDll,
    [ValidateSet('replace', 'reject', 'scope', 'scope-first', 'display-commit', 'display-exit', 'display-fail')]
    [string[]]$Cases = @('replace', 'reject', 'scope', 'scope-first', 'display-commit', 'display-exit', 'display-fail')
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "invoke-release-test.ps1")
. (Join-Path $PSScriptRoot "test-audio-wav.ps1")
if ($Cases -cnotlike 'display-*') {
    if (-not $InjectorDll) { throw 'Drag cases require -InjectorDll reload_window_inject.dll.' }
    $injector = [IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $InjectorDll).ProviderPath)
}

function Read-ReloadStatus([string]$Json) {
    if (-not $Json) { throw "Reload status snapshot is missing." }
    $status = ConvertFrom-Json -InputObject $Json
    if ($status.scope -cne "scripts" -or $status.session -isnot [string] -or $status.session -cne '0' -or
        $status.truncated -isnot [bool] -or $status.truncated -or
        ($status.reload_id -isnot [long] -and $status.reload_id -isnot [int]) -or
        ($status.total_errors -isnot [long] -and $status.total_errors -isnot [int]) -or
        $status.errors -isnot [array] -or $status.errors.Count -ne $status.total_errors -or
        $status.old_state_usable -isnot [bool]) {
        throw "Invalid reload status snapshot: $Json"
    }
    $status
}

function Format-ReloadStatus($Status) {
    $issues = if ($Status.errors.Count -gt 0) { $Status.errors.path -join "," } else { "no errors" }
    "$($Status.reload_id) / $($Status.phase) / $issues / $($Status.old_state_usable)"
}

function Get-ReloadTrace([string[]]$Lines) {
    foreach ($line in $Lines) {
        if ($line -cnotmatch '^\[(L\d+)\]\[[^]]+\]\[([^]]+)\] (.*)$') {
            if ($line -clike '[[]L*') { throw "Malformed diagnostic: $line" }
            continue
        }
        $level, $channel, $text = $Matches[1], $Matches[2], $Matches[3]
        if ($level -cne 'L1' -or $channel -ceq '关闭序列') { "[$level][$channel] $text" }
        elseif ($channel -ceq 'script') {
            if ($text -clike 'reload-window *' -or $text -clike '脚本钩子执行出错（继续关闭）*') { "[L1][script] $text" }
        } elseif ($channel -ceq 'reload') {
            if ($text -cmatch '^reload scripts 预检（(通过|失败) checked=[1-9][0-9]* errors=([0-9]+)）$') {
                "preflight $($Matches[1]) $($Matches[2])"
            } else { "[L1][reload] $text" }
        } elseif (($channel -ceq 'main' -and $text -ceq 'LuaWAG 启动') -or
            ($channel -ceq 'engine' -and ($text -cin @('关闭序列开始','关闭序列：Lua 状态已关闭','引擎关闭') -or
                $text -clike '关闭序列：on_game_exit *'))) { "[L1][$channel] $text" }
    }
}

function Get-ExpectedReloadTrace([string]$Scenario) {
    $s = '[L1][script] reload-window'; $ok = 'preflight 通过 0'; $commit = '[L1][reload] reload scripts 已提交'
    $scope = '[L2][reload] 拒绝 reload scope（probe-unsupported）'
    '[L1][main] LuaWAG 启动'
    if ($Scenario -clike 'display-*') {
        "$s old init $Scenario"; $ok; "$s old queued display and BGM"; "$s new init inherited display; mixer empty"
        if ($Scenario -ceq 'display-fail') {
            "$s inject outer boot error"
            '[L2][script] 缓存脚本执行失败（@Luminosa/WagLib/init.lua）'; '[L2][reload] 提交失败：新状态引导脚本执行失败'
        } else { $commit }
        if ($Scenario -ceq 'display-commit') { "$s new first ext inherited display"; "$s new display applied; old BGM in mixer" }
    } else {
        if ($Scenario -cin @('replace', 'reject')) { "$s old pool alive" }
        if ($Scenario -ceq 'scope-first') { "$s queued unsupported"; $scope; "$s status absent" }
        "$s staged A"; $ok; "$s pulse 1"; "$s queued B"
        switch ($Scenario) { 'replace' { $ok }; 'reject' { 'preflight 失败 1' }; default { $scope } }
        "$s pulse 2"; "$s changed disk"; "$s ext old 1"
        if ($Scenario -ceq 'reject') { "$s ext old 2"; "$s reject kept old pool" } else {
            $gen = if ($Scenario -ceq 'replace') { 'B' } else { 'A' }
            if ($Scenario -ceq 'replace') { "$s new pool clean; spawn alive" }
            "$s init $gen"; $commit; "$s ext $gen 1"; "$s ext $gen 2"
        }
    }
    '[L1][engine] 关闭序列开始'
    if ($Scenario -ceq 'reject') { "$s old exit" }
    if ($Scenario -clike 'display-*') { "$s new exit $Scenario" }
    '[L1][engine] 关闭序列：on_game_exit 已调用'; '[L1][engine] 关闭序列：Lua 状态已关闭'; '[L1][engine] 引擎关闭'
}

function Test-ReloadWindow([string]$Scenario) {
    $assets = @{ 'reload_case.txt' = [Text.Encoding]::ASCII.GetBytes($Scenario) }
    if ($Scenario -clike 'display-*') { $assets['reload.wav'] = New-TestWav 256 }
    else { $assets['reload_window_inject.dll'] = $injector }
    $run = Invoke-ReleaseTest -PackageDir $PackageDir -Fixture 'reload_window.lua' -Assets $assets `
        -ControlSnapshots @('after-a.json', 'after-b.json', 'reload_status.json')
    $trace = @(Get-ReloadTrace $run.Lines)
    $expected = @(Get-ExpectedReloadTrace $Scenario)
    $observed = "LuaWAG $($run.Version), engine exit=$($run.ExitCode)`nObserved: $($trace -join ' -> ')"
    if (($trace -join "`n") -cne ($expected -join "`n")) {
        throw "Reload handling or execution receipts do not match.`nExpected: $($expected -join ' -> ')`n$observed"
    }

    $a = Read-ReloadStatus $run.DebugFiles["after-a.json"]
    $b = Read-ReloadStatus $run.DebugFiles["after-b.json"]
    $final = Read-ReloadStatus $run.DebugFiles["reload_status.json"]
    $actual = @(Format-ReloadStatus $a; Format-ReloadStatus $b; Format-ReloadStatus $final)
    $ready = "1 / ready / no errors / True"
    $expectedStatus = switch ($Scenario) {
        "replace" { @($ready, "2 / ready / no errors / True", "2 / committed / no errors / False") }
        "reject" {
            $rejected = "2 / rejected / Project/main.lua / True"
            @($ready, $rejected, $rejected)
        }
        "scope" { @($ready, $ready, "1 / committed / no errors / False") }
        "scope-first" { @($ready, $ready, "1 / committed / no errors / False") }
        default {
            $lastPhase = if ($Scenario -ceq 'display-fail') { 'runtime_failed' } else { 'committed' }
            @($ready, '1 / committing / no errors / False', "1 / $lastPhase / no errors / False")
        }
    }
    if (($actual -join "`n") -cne ($expectedStatus -join "`n") -or
        $a.session -cne $b.session -or $a.session -cne $final.session -or
        ($Scenario -cin @("scope", "scope-first") -and $run.DebugFiles["after-a.json"] -cne $run.DebugFiles["after-b.json"])) {
        throw "Reload snapshot regression; execution receipts matched.`n$observed`nExpected snapshots: $($expectedStatus -join ' -> ')`nObserved snapshots: $($actual -join ' -> ')"
    }
    if ($Scenario -ceq "reject" -and ($b.errors[0].message -cnotmatch "unexpected symbol near '@'" -or
            $final.errors[0].message -cnotmatch "unexpected symbol near '@'")) {
        throw "Rejection did not contain the injected syntax error.`n$observed"
    }
    Write-Host "PASS reload-window $Scenario (LuaWAG $($run.Version), engine exit=$($run.ExitCode))"
    Write-Host "  $($trace -join ' -> ')"
    Write-Host "  $($actual -join ' -> ')"
}

$failed = @()
foreach ($scenario in $Cases) {
    try {
        Test-ReloadWindow $scenario
    } catch {
        Write-Host "FAIL reload-window ${scenario}: $($_.Exception.Message)"
        $failed += $scenario
    }
}
if ($failed.Count -gt 0) { throw "Reload-window cases did not pass: $($failed -join ', ')." }
