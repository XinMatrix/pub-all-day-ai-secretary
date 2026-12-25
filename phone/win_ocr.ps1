param(
  [string]$PdfPath = '',
  [string]$ImagePath = '',
  [Parameter(Mandatory=$true)][string]$OutDir,
  [int]$Width = 1600,
  [string]$Language = 'zh-Hans-CN'
)
# Windows-only OCR helper (called by win_ocr.py).
# Uses the built-in Windows.Media.Ocr engine (zh-Hans-CN / en-US etc. must be
# installed in Windows language features).  Renders PDF pages with
# Windows.Data.Pdf, or OCRs a single image.  Writes pages.json in OutDir as
# UTF-8: [{"page":1,"text":"..."}].  No network, no third-party packages.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Foundation, ContentType = WindowsRuntime]
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
$asTaskAction = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction'
})[0]

function Await($op, $type) {
    $task = $asTaskGeneric.MakeGenericMethod($type).Invoke($null, @($op))
    if (-not $task.Wait(60000)) { throw 'OCR operation timed out' }
    return $task.Result
}
function AwaitAction($op) {
    $task = $asTaskAction.Invoke($null, @($op))
    if (-not $task.Wait(60000)) { throw 'OCR render timed out' }
}

$lang = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | Where-Object { $_.LanguageTag -eq $Language } | Select-Object -First 1
if ($null -eq $lang) { throw ('OCR language not installed: ' + $Language) }
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
if ($null -eq $engine) { throw 'OCR engine unavailable' }

function Get-OcrText([string]$path) {
    $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
    $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    try {
        $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $lines = @()
        foreach ($line in $result.Lines) { $lines += $line.Text }
        return ($lines -join "`n")
    } finally {
        $stream.Dispose()
    }
}

if (-not (Test-Path -LiteralPath $OutDir)) { New-Item -ItemType Directory -Force -Path $OutDir | Out-Null }
$pages = @()
if ($ImagePath -ne '') {
    if (-not (Test-Path -LiteralPath $ImagePath)) { throw 'Image not found' }
    $text = Get-OcrText (Resolve-Path -LiteralPath $ImagePath).Path
    $pages += @{ page = 1; text = $text }
} else {
    if ($PdfPath -eq '' -or -not (Test-Path -LiteralPath $PdfPath)) { throw 'PDF not found' }
    $null = [Windows.Data.Pdf.PdfDocument, Windows.Data.Pdf, ContentType = WindowsRuntime]
    $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync((Resolve-Path -LiteralPath $PdfPath).Path)) ([Windows.Storage.StorageFile])
    $doc = Await ([Windows.Data.Pdf.PdfDocument]::LoadFromFileAsync($file)) ([Windows.Data.Pdf.PdfDocument])
    for ($i = 0; $i -lt $doc.PageCount; $i++) {
        $page = $doc.GetPage($i)
        $png = Join-Path $OutDir ('page-{0}.png' -f ($i + 1))
        try {
            $fs = [System.IO.File]::Open($png, 'Create', 'Write')
            $ras = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($fs)
            $opt = New-Object Windows.Data.Pdf.PdfPageRenderOptions
            $opt.DestinationWidth = $Width
            AwaitAction ($page.RenderToStreamAsync($ras, $opt))
            $ras.Dispose()
            $fs.Dispose()
        } finally { $page.Dispose() }
        $text = Get-OcrText $png
        $pages += @{ page = $i + 1; text = $text }
        Remove-Item -LiteralPath $png -ErrorAction SilentlyContinue
    }
}
$json = ConvertTo-Json -InputObject @($pages) -Depth 4 -Compress
[System.IO.File]::WriteAllText((Join-Path $OutDir 'pages.json'), $json, (New-Object System.Text.UTF8Encoding($false)))
Write-Output ('pages=' + $pages.Count)
