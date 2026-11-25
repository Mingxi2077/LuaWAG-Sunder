param(
    [Parameter(Mandatory = $true)]
    [string]$PackageDir
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "invoke-release-test.ps1")

# A 2x1, 24-bit BMP keeps the image query independent of the packaged demo.
$bmp = [Convert]::FromBase64String("Qk0+AAAAAAAAADYAAAAoAAAAAgAAAAEAAAABABgAAAAAAAgAAAAAAAAAAAAAAAAAAAAAAAAAAAD/AP8AAAA=")
$run = Invoke-ReleaseTest -PackageDir $PackageDir -Fixture "normal_exit.lua" -Assets @{ "exit-probe.bmp" = $bmp }

$events = @(foreach ($line in $run.Lines) {
    if ($line -cmatch '^\[L1\]\[[^]]+\](\[script\] normal-exit .+|\[engine\] 关闭序列.*|\[audio\] 音频设备已关闭)$') {
        $Matches[1]
    }
})
$expected = @(
    "[script] normal-exit ready image=2x1"
    "[script] normal-exit request"
    "[engine] 关闭序列开始"
    "[script] normal-exit hook calls=1 finalizers=0 retained=true"
    "[engine] 关闭序列：on_game_exit 已调用"
    "[script] normal-exit finalizer calls=1 hooks=1 same=true image=2x1"
    "[engine] 关闭序列：Lua 状态已关闭"
    "[engine] 关闭序列：字体表已关闭"
    "[engine] 关闭序列：输入接线已断开"
    "[audio] 音频设备已关闭"
    "[engine] 关闭序列：SDL 已关闭"
)
if (($events -join "`n") -cne ($expected -join "`n")) {
    $tail = ($run.Lines | Select-Object -Last 15) -join "`n"
    throw "Unexpected normal-exit events (LuaWAG $($run.Version), exit=$($run.ExitCode)).`nExpected:`n$($expected -join "`n")`nObserved:`n$($events -join "`n")`nLog tail:`n$tail"
}
Write-Host "PASS normal-exit (LuaWAG $($run.Version), exit=$($run.ExitCode))"
$events | ForEach-Object { Write-Host "  $_" }
