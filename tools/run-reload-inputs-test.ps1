param(
    [Parameter(Mandatory = $true)][string]$PackageDir,
    [switch]$ExplicitRoot,
    [switch]$NativeOnly,
    [switch]$GcRejected
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "invoke-release-test.ps1")

if ($NativeOnly -and $GcRejected) { throw 'NativeOnly and GcRejected are separate cases.' }

if ($NativeOnly) {
    $run = Invoke-ReleaseTest -PackageDir $PackageDir -NativeReload -ExplicitRoot:$ExplicitRoot `
        -ControlSnapshots @('reload_status.json')
    $status = ConvertFrom-Json -InputObject $run.DebugFiles['reload_status.json']
    if ($status.scope -cne 'scripts' -or $status.phase -cne 'committed' -or $status.reload_id -ne 1 -or
        $status.old_state_usable -ne $false -or $status.total_errors -ne 0 -or
        @($run.Lines -cmatch '^\[L[234]\]').Count) {
        throw "Native-only reload did not finish cleanly: $($run.DebugFiles['reload_status.json'])"
    }
    Write-Host "PASS reload-inputs native-only (no Project directory, engine exit=$($run.ExitCode))"
    return
}

if ($GcRejected) {
    $gcAssets = @{
        'reload_gc_mode.txt' = [Text.Encoding]::ASCII.GetBytes('rejected')
        '../Theme/gc_bad.lua' = [Text.Encoding]::ASCII.GetBytes('return true')
        '../Theme/gc_side_effect.lua' = [Text.Encoding]::ASCII.GetBytes('_G.reload_gc_candidate_executed = true')
    }
    $run = Invoke-ReleaseTest -PackageDir $PackageDir -Fixture 'reload_inputs.lua' -Assets $gcAssets `
        -ControlSnapshots @('reload_status.json') -ExplicitRoot:$ExplicitRoot
    $status = ConvertFrom-Json -InputObject $run.DebugFiles['reload_status.json']
    if ($status.scope -cne 'scripts' -or $status.phase -cne 'rejected' -or $status.reload_id -ne 1 -or
        $status.old_state_usable -ne $true -or $status.total_errors -ne 1 -or $status.truncated -ne $false -or
        @($status.errors).Count -ne 1 -or $status.errors[0].path -cne 'Theme/gc_bad.lua' -or
        $status.errors[0].message -cnotmatch "unexpected symbol near '@'") {
        throw "Wrong GC rejection: $($run.DebugFiles['reload_status.json'])"
    }
    $observed = @($run.Lines -cmatch '^\[L1\]\[[^]]+\]\[script\] reload-inputs ' -creplace '^.*?reload-inputs ', '')
    $expected = @('gc stopped; rejection queued', 'gc rejection kept old VM; stopped=true candidate=nil finalizers=0->1')
    if (($observed -join "`n") -cne ($expected -join "`n") -or @($run.Lines -cmatch '^\[L[234]\]').Count) {
        throw "GC rejection did not match: $($run.Lines -join "`n")"
    }
    Write-Host "PASS reload-inputs GC rejection (LuaWAG $($run.Version), engine exit=$($run.ExitCode))"
    Write-Host "  $($observed -join ' -> ')"
    return
}

$assets = @{
    'reload_gc_mode.txt' = ''
    'generation.txt' = 'old'
    'auto_removed.lua' = '_G.probe_removed = "ready"'
    'auto_original.lua' = 'return "original"'
    'auto_added.lua' = ''
    'auto_renamed.lua' = ''
    '../WagLib/phase3_early.lua' = 'return "ready"'
    '../WagLib/phase3_late.lua' = 'return "ready"'
    '../WagLib/phase3_late_added.lua' = ''
    '../Theme/choice.lua' = 'return "file"'
    '../Theme/choice/init.lua' = 'return "init"'
    '../Theme/folder/item.lua' = 'return "nested"'
    '../Theme/folder.item.lua' = 'return "literal"'
    '../Theme/preloaded.lua' = 'return "file"'
    '../Theme/outside.lua' = 'return "managed"'
    '../Theme/vanishing.lua' = 'return "ready"'
    '../Theme/path_alias.lua' = 'return "managed"'
    '../Theme/Upper.LUA' = 'return "ready"'
    '../Theme/custom.wagmod' = 'return "external-old"'
    '../../external/Theme/outside.lua' = 'return "external"'
    '../../external/Theme/vanishing.lua' = 'return "external"'
    '../../external/Theme/path_alias.lua' = 'return "wrong external"'
}
foreach ($name in @($assets.Keys)) {
    $assets[$name] = [Text.Encoding]::ASCII.GetBytes($assets[$name])
}
$run = Invoke-ReleaseTest -PackageDir $PackageDir -Fixture 'reload_inputs.lua' -Assets $assets `
    -ControlSnapshots @('phase3_ready.json', 'reload_status.json') -ExplicitRoot:$ExplicitRoot
$ready = ConvertFrom-Json -InputObject $run.DebugFiles['phase3_ready.json']
$final = ConvertFrom-Json -InputObject $run.DebugFiles['reload_status.json']
if ($ready.scope -cne 'scripts' -or $ready.phase -cne 'ready' -or $final.phase -cne 'committed' -or
    $ready.reload_id -ne 1 -or $final.reload_id -ne $ready.reload_id -or
    $final.session -cne $ready.session -or $ready.old_state_usable -ne $true -or
    $final.old_state_usable -ne $false -or $ready.total_errors -ne 0 -or $final.total_errors -ne 0) {
    throw "Unexpected reload status: $($run.DebugFiles['phase3_ready.json']) / $($run.DebugFiles['reload_status.json'])"
}
$expected = @(
    'old resolution=file nested preload external'
    'old Win32 alias=managed'
    'old extensions=ready external-old'
    'old paused; queued'
    'old changed disk after ready'
    'new resolution=file nested preload external'
    'new Win32 alias=managed'
    'new extensions=ready external-live'
    'new init; early ready'
    'auto removed=ready added=nil renamed=nil'
    'new first Ext paused'
    'new Pause 1'
    'late added target-not-found; side-effect=nil loaded=nil'
    'late value=ready added=missing removed=ready first_pause_render=true'
    'new Pause 2'
    'new Main 3'
    'new Main render 3'
)
$observed = @($run.Lines -cmatch '^\[L1\]\[[^]]+\]\[script\] reload-inputs ' -creplace '^.*?reload-inputs ', '')
$unexpected = @($run.Lines -cmatch '^\[L[234]\]')
if (($observed -join "`n") -cne ($expected -join "`n") -or $unexpected.Count) {
    throw "Reload inputs did not match.`nExpected: $($expected -join ' -> ')`nObserved: $($observed -join ' -> ')`nDiagnostics: $($unexpected -join "`n")"
}
Write-Host "PASS reload-inputs (LuaWAG $($run.Version), engine exit=$($run.ExitCode))"
Write-Host "  $($observed -join ' -> ')"
