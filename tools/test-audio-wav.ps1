function New-TestWav([int]$Frames, [int16]$Amplitude = 0) {
    $stream = [IO.MemoryStream]::new()
    $write = [IO.BinaryWriter]::new($stream)
    try {
        $ascii = [Text.Encoding]::ASCII
        $length = [uint32]($Frames * 4)
        $write.Write($ascii.GetBytes("RIFF"))
        $write.Write([uint32](36 + $length))
        $write.Write($ascii.GetBytes("WAVEfmt "))
        $write.Write([uint32]16)
        $write.Write([uint16]1)
        $write.Write([uint16]2)
        $write.Write([uint32]44100)
        $write.Write([uint32]176400)
        $write.Write([uint16]4)
        $write.Write([uint16]16)
        $write.Write($ascii.GetBytes("data"))
        $write.Write($length)
        for ($i = 0; $i -lt $Frames; $i++) {
            $sample = if ($i -band 32) { [int16](-$Amplitude) } else { $Amplitude }
            $write.Write($sample)
            $write.Write($sample)
        }
        return ,$stream.ToArray()
    } finally {
        $write.Dispose()
    }
}
