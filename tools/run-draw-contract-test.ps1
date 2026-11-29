param(
    [Parameter(Mandatory = $true)]
    [string]$PackageDir,
    [Parameter(Mandatory = $true)]
    [string]$ProbeExe
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "invoke-release-test.ps1")

function New-SolidBmp([byte]$Red, [byte]$Green, [byte]$Blue) {
    # 2x1 24-bit BMP. The two BGR triples start at byte 54.
    $bytes = [Convert]::FromBase64String("Qk0+AAAAAAAAADYAAAAoAAAAAgAAAAEAAAABABgAAAAAAAgAAAAAAAAAAAAAAAAAAAAAAAAAAAD/AP8AAAA=")
    for ($offset = 54; $offset -le 57; $offset += 3) {
        $bytes[$offset] = $Blue
        $bytes[$offset + 1] = $Green
        $bytes[$offset + 2] = $Red
    }
    return ,$bytes
}

# Diagnostic external shader: a flat instanced light, no project-specific falloff.
# The old ordering fixture uses black (neutral additive). The green self_only
# light is placed in light space but samples the actual geometry mask in band space.
$lightVertex = @"
#version 330 core
layout(location=0) in vec2 corner;
layout(location=1) in vec2 center;
layout(location=2) in vec2 extent;
layout(location=3) in vec4 color;
layout(location=7) in float flags;
uniform vec4 u_light_space;
out vec2 world;
flat out vec3 tint;
flat out float selfOnly;
void main() {
    world = center + (corner - 0.5) * extent;
    vec2 uv = (world - u_light_space.xy) / u_light_space.zw;
    gl_Position = vec4(uv * 2.0 - 1.0, 0.0, 1.0);
    tint = color.rgb;
    selfOnly = flags;
}
"@
$lightFragment = @"
#version 330 core
in vec2 world;
flat in vec3 tint;
flat in float selfOnly;
uniform sampler2D u_band_mask;
uniform vec4 u_band_space;
out vec4 frag;
void main() {
    float coverage = 1.0;
    if (selfOnly > 0.0) {
        if (any(lessThanEqual(u_band_space.zw, vec2(0.0)))) discard;
        vec2 uv = (world - u_band_space.xy) / u_band_space.zw;
        coverage = texture(u_band_mask, uv).r;
    }
    frag = vec4(tint * coverage, 1.0);
}
"@
$segmentFragment = @"
#version 330 core
in vec2 v_uv;
uniform vec4 u_params;
out vec4 frag;
void main() {
    frag = vec4(v_uv.x < 0.5 ? u_params.rgb : vec3(1.0) - u_params.rgb, 1.0);
}
"@
$assets = @{
    "input_batch_inject.dll" = [IO.File]::ReadAllBytes((Join-Path (Split-Path (Resolve-Path -LiteralPath $ProbeExe)) 'input_batch_inject.dll'))
    "black.bmp" = New-SolidBmp 0 0 0
    "red.bmp" = New-SolidBmp 255 0 0
    "blue.bmp" = New-SolidBmp 0 0 255
    "green.bmp" = New-SolidBmp 0 255 0
    "light.vs" = [Text.Encoding]::ASCII.GetBytes($lightVertex)
    "light.fs" = [Text.Encoding]::ASCII.GetBytes($lightFragment)
    "segment.fs" = [Text.Encoding]::ASCII.GetBytes($segmentFragment)
}
$diagRoot = (New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString('N')))).FullName
$priorDiag = $env:WAG_DRAW_CONTRACT_DIAGNOSTICS
try {
    $env:WAG_DRAW_CONTRACT_DIAGNOSTICS = $diagRoot
    $run = Invoke-ReleaseTest -PackageDir $PackageDir -ProbeExe $ProbeExe -Fixture "draw_contract.lua" -Assets $assets
    $exported = @(Get-Content -LiteralPath (Join-Path $diagRoot 'debug/errors.jsonl') -Encoding UTF8 |
        ForEach-Object { $_ | ConvertFrom-Json } | Where-Object cls -ceq 'light_budget')
    $perf = @(Get-Content -LiteralPath (Join-Path $diagRoot 'debug/perf_log.jsonl') -Encoding UTF8 |
        ForEach-Object { $_ | ConvertFrom-Json })
} finally {
    $env:WAG_DRAW_CONTRACT_DIAGNOSTICS = $priorDiag
    $debugDir = Join-Path $diagRoot 'debug'
    if ([IO.Directory]::Exists($debugDir)) {
        foreach ($name in @('errors.jsonl', 'perf_log.jsonl', 'pool_log.jsonl')) {
            [IO.File]::Delete((Join-Path $debugDir $name))
        }
        [IO.Directory]::Delete($debugDir)
    }
    [IO.Directory]::Delete($diagRoot)
}
$errors = @($run.Lines -cmatch '^\[L2\]\[[^]]+\]\[error\]')
$failed = @($run.Lines -cmatch '^\[L\d+\]\[[^]]+\]\[draw-contract\] FAIL\b')
$observed = @($run.Lines -cmatch '^\[L1\]\[[^]]+\]\[draw-contract\] PASS ')
$expectedNames = @(
    "sprite sampler bindings restored", "first sprite texture", "second sprite uses unit zero sampler",
    "sprite samplers exclude scene write texture",
    "segment initial mul", "segment add variant", "segment returned mul", "segment mul after custom",
    "custom wide left UV", "custom wide right UV", "custom narrow left params", "custom narrow right UV",
    "foreign VAO kept its EBO", "foreign EBO sentinel intact", "foreign VBO sentinel intact",
    "active lights before sleep", "idle sleep records zero work", "rejected sleep commit generated no primitives",
    "rejected sleep commit left counters unchanged", "rejected sleep commit retained light",
    "restored frame generated primitives", "restored frame counted only legal light work",
    "control frame generated primitives", "recovery matches control without rejected commit",
    "retained green light drawn by restored band", "no replay of rejected light over blue",
    "default 256 below warning", "default 257 counts lights", "active ninth commit warns before tenth",
    "empty sleep commit counts without light work", "active fill warning survives default 257",
    "first explicit 257 warns before default 300",
    "explicit 257 does not warn again", "large representable fill", "within-pass fill saturates",
    "cross-pass fill saturates", "single light fill saturates", "native next frame rounds each light",
    "frame preserves disabled blend after hook", "frame preserves enabled blend after hook",
    "default light pass enables blend before present",
    "warm light fill recorded", "next frame light fill retained", "light fill accumulates across bands",
    "no lights clears frame statistics", "default light pass records warm statistics",
    "quad after full batch survives", "texture change at full batch survives",
    "sorted equal key red then blue", "sorted equal key blue then red", "sort source precedes blend",
    "sort blend precedes sequence", "sort does not group textures", "sorted texture exposed strip",
    "sorted item 2048", "sorted item 2049", "sorted item 65535", "sorted item 65536",
    "source index 65535", "source index 65536",
    "short sorted segment after long reverse",
    "stage blue", "stage red (Ext queued first)", "layer blue", "layer red", "z blue", "z red",
    "empty light band blue", "empty light band red", "selected light band red", "selected light band blue",
    "killed before collect", "collected before write, kill and unload", "moved after collect",
    "snapshot upper marker", "snapshot lower mirror",
    "no implicit snapshot", "cold light returns to scene", "draw after cold light", "warm light returns to scene",
    "frame present restores blend", "lower bar", "lower scene edge", "upper scene edge", "upper bar",
    "nearest red edge", "nearest blue edge", "letterbox corner source upper", "letterbox corner source lower",
    "crop upper red", "crop lower black", "next frame alpha red over blue", "stretch fills former bar",
    "linear red edge", "linear blue edge", "letterbox corner copy upper", "letterbox corner copy lower",
    "stretch corner source upper", "stretch corner source lower", "stretch corner copy upper", "stretch corner copy lower",
    "uncaptured live upper bar", "unrequested frame retains previous output", "cold mask returns to scene",
    "mask preserves script alpha over blue", "mask preserves container alpha over blue",
    "cold self_only member", "cold self_only nonmember", "warm mask returns to scene", "different spaces member",
    "different spaces nonmember", "no light at doubled x", "render-hook crop returns to scene",
    "draw after render-hook crop", "present preserves disabled blend", "present preserves enabled blend",
    "viewport request frame old position lit", "viewport request frame new position dark",
    "viewport next frame new position lit", "viewport next frame old position dark",
    "even light edge", "even below light edge", "even mask edge", "even below mask edge",
    "odd light edge", "odd below light edge", "odd mask edge", "odd below mask edge",
    "container higher layer wins", "container lower layer strip", "container higher z wins", "container lower z strip",
    "container before cut strip", "container after cut wins", "container after cut strip", "reuse destination initially empty",
    "retired slot old position clear", "reused slot next frame visible",
    "logic emit left no queued tile", "render emit drew moved tile",
    "rotated container mask tip", "rotated container mask exterior", "transparent container red blue red",
    "sorted same texture container tint", "sorted same texture exposed strip", "container after earlier script",
    "tied script after container", "mixed batch retains container prefix",
    "shutdown cleared window", "shutdown cleared render context"
)
$names = @($observed -creplace '^\[L1\]\[[^]]+\]\[draw-contract\] PASS (.+?) \| .+$', '$1')
$badNames = @(foreach ($name in $expectedNames) {
    $count = @($names -ceq $name).Count
    if ($count -ne 1) { "'$name' appeared $count times" }
})
$scriptPrefix = '^\[L1\]\[[^]]+\]\[script\] draw-contract '
$scriptLines = @($run.Lines -cmatch $scriptPrefix -creplace $scriptPrefix, '')
$observations = @($scriptLines -cmatch '^OBS stale stretch after letterbox=[1-9]\d*x[1-9]\d*$')
$observations += @($run.Lines -cmatch '^\[L1\]\[[^]]+\]\[draw-contract\] OBS stale corner pixel=568,(416|384) rgb=\d+,\d+,\d+ gl=0x0$')
# Stale geometry is an observation, not an API guarantee. Do not require its current size or colors.
$scriptExpected = @('init emit rejected', 'geometry scene=320x120 frame=320x120 output=640x480 letterbox nearest',
    'requested snapshot 2', 'requested snapshot 3', 'crop=16x32 stretch linear', 'letterbox corner=16x16',
    'requested snapshot 4', 'stretch corner=16x32', 'requested snapshot 6', 'requested snapshot 7', 'requested snapshot 8',
    'requested snapshot 9', 'requested snapshot 10', 'logic emit rejected')
$budgetWarnings = @($run.Lines -cmatch '^\[L2\]\[[^]]+\]\[light\] ')
if ($budgetWarnings.Count -ne 3 -or $budgetWarnings[0] -cnotmatch 'commit 次数超过 8（本帧 9 次）$' -or
    $budgetWarnings[1] -cnotmatch '光图填充超过 32×（fill=39\.269907）$' -or
    $budgetWarnings[2] -cnotmatch '光源数超过 256（本带 257 盏（建议拆带））$') {
    throw "Unexpected light budget warnings:`n$($budgetWarnings -join "`n")"
}
$triggers = @($exported | ForEach-Object { "$($_.frame) $($_.got)" })
if (($triggers -join '|') -cne '27 commits=9;|29 fill=39.269907;|30 lights=257;') {
    throw "Incorrect light_budget trigger values: $($triggers -join ', ')"
}
$tail = @($perf | Where-Object { $_.frame -ge 27 } | ForEach-Object {
    "$($_.frame) $($_.light_commits) $($_.light_lights) $($_.light_fill_ratio)"
})
if (($tail -join '|') -cne '27 11 1 19.635|28 1 0 0|29 2 257 39.271|30 1 300 0.003|31 1 2 0.001') {
    throw "Incorrect light workload totals: $($tail -join ', ')"
}
$contractLines = @($scriptLines -cnotmatch '^OBS ')
if ($observed.Count -ne $expectedNames.Count -or $badNames.Count -gt 0 -or $failed.Count -gt 0 -or
    ($contractLines -join "`n") -cne ($scriptExpected -join "`n") -or $errors.Count -gt 0 -or
    $observations.Count -ne 3 -or @($observations -cmatch 'pixel=568,416 ').Count -ne 1 -or
    @($observations -cmatch 'pixel=568,384 ').Count -ne 1) {
    throw "Draw-contract receipts mismatch.`n$(($badNames + $errors + $failed + $scriptLines + $observed + $observations) -join "`n")"
}
Write-Host "PASS draw-contract $($observed.Count)/$($expectedNames.Count) (test probe, LuaWAG $($run.Version) Release libraries, exit=$($run.ExitCode))"
Write-Host "  light_budget (frame got): $($triggers -join ' | ')"
Write-Host "  perf (frame commits lights fill_ratio): $($tail -join ' | ')"
($observed + $scriptLines + @($observations -cmatch 'pixel=568,')) | ForEach-Object { Write-Host "  $_" }
