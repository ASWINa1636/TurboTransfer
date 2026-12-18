param(
    [Parameter(Mandatory)][string] $Program,
    [string] $Directory = [IO.Path]::GetTempPath(),
    [ValidateRange(1, 65536)][int] $SizeMiB = 256,
    [ValidateRange(1, 100)][int] $Runs = 3
)
$ErrorActionPreference = 'Stop'
$exe = (Resolve-Path -LiteralPath $Program).Path
$parent = (Resolve-Path -LiteralPath $Directory).Path
$work = Join-Path $parent ('turbo-bench-' + [guid]::NewGuid())
$null = New-Item -ItemType Directory -Path $work
$src = Join-Path $work 'source.bin'
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
try {
    $stream = [IO.File]::Open($src, 'CreateNew', 'Write', 'None')
    try {
        $block = New-Object byte[] (1MB)
        for ($i = 0; $i -lt $SizeMiB; $i++) {
            $rng.GetBytes($block)
            $stream.Write($block, 0, $block.Length)
        }
        $stream.Flush($true)
    } finally {
        $stream.Dispose()
    }
    $expected = (Get-FileHash -LiteralPath $src -Algorithm SHA256).Hash
    for ($run = 1; $run -le $Runs; $run++) {
        $dst = Join-Path $work "copy-$run.bin"
        $result = & $exe $src $dst
        if ($LASTEXITCODE -ne 0) { throw "Transfer $run failed" }
        if ($result -notmatch '^([0-9]+) bytes in ([0-9.eE+-]+) seconds$') {
            throw "Unexpected measurement: $result"
        }
        $seconds = [double]::Parse($Matches[2], [Globalization.CultureInfo]::InvariantCulture)
        if ([long]$Matches[1] -ne ([long]$SizeMiB * 1MB)) { throw 'Incorrect byte count' }
        if ((Get-FileHash -LiteralPath $dst -Algorithm SHA256).Hash -ne $expected) {
            throw "Integrity mismatch in $dst"
        }
        [pscustomobject]@{ Run = $run; MiB = $SizeMiB; Seconds = $seconds
            MiBPerSecond = [Math]::Round($SizeMiB / $seconds, 2); SHA256 = $expected }
        Remove-Item -LiteralPath $dst
    }
} finally {
    $rng.Dispose()
    if (Test-Path -LiteralPath $src) { Remove-Item -LiteralPath $src }
    if (-not (Get-ChildItem -LiteralPath $work -Force)) { [IO.Directory]::Delete($work) }
}
