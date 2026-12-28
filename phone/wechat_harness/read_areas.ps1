# Only processes a local, already captured DSH image. No desktop APIs.
param([Parameter(Mandatory)][string]$Image,[switch]$Bubbles)
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
trap {
    [Console]::Error.WriteLine(('OCR_FAIL {0} {1} {2}' -f $_.InvocationInfo.ScriptLineNumber,$_.Exception.GetType().Name,($_.FullyQualifiedErrorId -replace '[^a-zA-Z0-9,._-]','').Substring(0,[math]::Min(($_.FullyQualifiedErrorId -replace '[^a-zA-Z0-9,._-]','').Length,36))))
    exit 2
}
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]
$null=[Windows.Storage.Streams.InMemoryRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
$taskMethod=[System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {$_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation' + [char]96 + '1'} | Select-Object -First 1
function Wait-LocalResult($op,[Type]$type) {
    $task=$taskMethod.MakeGenericMethod($type).Invoke($null,@($op))
    $task.GetAwaiter().GetResult()
}
$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('zh-Hans-CN'))
if(!$engine){throw 'Chinese OCR unavailable'}
$src=[Drawing.Bitmap]::new($Image)
$scale=$src.Width/1707
function Read-LocalArea($x,$y,$w,$h,$k){
    $b=[Drawing.Bitmap]::new(($w*$k),($h*$k))
    $g=[Drawing.Graphics]::FromImage($b)
    $g.InterpolationMode=[Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $a=[Drawing.Imaging.ImageAttributes]::new()
    $m=[Drawing.Imaging.ColorMatrix]::new()
    if($src.GetPixel([int](($x+3)*$scale),[int](($y+3)*$scale)).GetBrightness() -lt 0.5){
        $m.Matrix00=-1;$m.Matrix11=-1;$m.Matrix22=-1
        $m.Matrix40=1;$m.Matrix41=1;$m.Matrix42=1
    }
    $a.SetColorMatrix($m)
    $stream=[Windows.Storage.Streams.InMemoryRandomAccessStream]::new()
    try {
        $g.DrawImage($src,[Drawing.Rectangle]::new(0,0,$b.Width,$b.Height),[int]($x*$scale),[int]($y*$scale),[int]($w*$scale),[int]($h*$scale),[Drawing.GraphicsUnit]::Pixel,$a)
        $io=[System.IO.WindowsRuntimeStreamExtensions]::AsStream($stream)
        $b.Save($io,[Drawing.Imaging.ImageFormat]::Png)
        $io.Flush();$stream.Seek(0)
        $dec=Wait-LocalResult ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bits=Wait-LocalResult ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        try{$res=Wait-LocalResult ($engine.RecognizeAsync($bits)) ([Windows.Media.Ocr.OcrResult])}finally{$bits.Dispose()}
        foreach($line in $res.Lines){
            if($Bubbles -and $x -eq 418){
                $left=[double]::PositiveInfinity
                $right=0.0
                foreach($word in $line.Words){
                    $box=$word.BoundingRect
                    $left=[Math]::Min($left,[double]$box.X/$k)
                    $right=[Math]::Max($right,([double]$box.X+[double]$box.Width)/$k)
                }
                if($left -lt 10 -or $left -gt 37 -or $right -ge ($w-6)){continue}
            }
            $line.Text -replace '\s+',''
        }
    }finally{$g.Dispose();$a.Dispose();$b.Dispose();$stream.Dispose()}
}
try{
    if([Math]::Abs($src.Width/$src.Height-1707/960) -gt .035){throw 'layout'}
    $rows=foreach($k in 3,4,2){
        if($Bubbles){
            [ordered]@{title=@(Read-LocalArea 355 34 220 49 $k);last=@(Read-LocalArea 418 480 750 257 $k)}
        }else{
            [ordered]@{title=@(Read-LocalArea 355 34 220 49 $k);last=@(Read-LocalArea 418 679 182 58 $k)}
        }
    }
    ConvertTo-Json -Depth 4 -Compress -InputObject @($rows)
}finally{$src.Dispose()}
