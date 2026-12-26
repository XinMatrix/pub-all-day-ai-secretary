param([Parameter(Mandatory)][string]$Out,[Parameter(Mandatory)][string]$Model,
      [string]$Sdk=$env:ANDROID_HOME,[string]$NdkVersion='28.2.13676358')
$ErrorActionPreference='Stop'
$Out=[IO.Path]::GetFullPath($Out)
New-Item -ItemType Directory -Path "$Out\models" -Force | Out-Null
$env:TEMP=$Out
$env:TMP=$Out
function Get-VoiceDependency($Name,$Url,$Hash) {
    $file=Join-Path $Out $Name
    if (!(Test-Path -LiteralPath $file)) {Invoke-WebRequest $Url -OutFile $file}
    if ((Get-FileHash $file).Hash -ne $Hash) {throw "Check hash for $Name"}
}
$git='https://github.com/k2-fsa/sherpa-onnx/releases/download'
$small='sherpa-onnx-streaming-zipformer-small-ctc-zh-int8-2025-04-01'
Get-VoiceDependency 'local-zh.tar.bz2' "$git/asr-models/$small.tar.bz2" 'B3B309F7CE4A737195FCC6963EA19B0653A7D3401580AF5AE0D3E284CBB71F0B'
& tar.exe -xf "$Out\local-zh.tar.bz2" -C $Out
if($LASTEXITCODE){throw 'Local Chinese ASR extraction failed'}
New-Item -ItemType Directory -Force -Path "$Out\asr"|Out-Null
foreach($f in 'tokens.txt','model.int8.onnx'){Copy-Item -LiteralPath "$Out\$small\$f" -Destination "$Out\asr"}
$raw='https://raw.githubusercontent.com'
Get-VoiceDependency 'android.tar.bz2' "$git/v1.13.8/sherpa-onnx-v1.13.8-android.tar.bz2" '2ff63469a71cb6009aa2e3ed5f4a670f8abdcbe4bb9ffd23776afc792a6b4f44'
Get-VoiceDependency 'c-api.h' "$raw/k2-fsa/sherpa-onnx/v1.13.8/sherpa-onnx/c-api/c-api.h" '2A1B95084BE8FD1DEB3228FCAD2FD3F7F0258B64582F7402281EC174C7B7F4CE'
Get-VoiceDependency 'silero_vad.onnx' "$git/asr-models/silero_vad.onnx" '9E2449E1087496D8D4CABA907F23E0BD3F78D91FA552479BB9C23AC09CBB1FD6'
Get-VoiceDependency 'qr.jar' 'https://repo.maven.apache.org/maven2/com/google/zxing/core/3.5.3/core-3.5.3.jar' '8D8064C1636FDAEF7189DD9055C7D59950A8940A12F2293956446EC3C109FD82'
Get-VoiceDependency 'SHERPA.txt' "$raw/k2-fsa/sherpa-onnx/v1.13.8/LICENSE" 'CFC7749B96F63BD31C3C42B5C471BF756814053E847C10F3EB003417BC523D30'
Get-VoiceDependency 'SILERO.txt' "$raw/snakers4/silero-vad/master/LICENSE" '2E63E9A38B6E8FC0C7BC37CE174CACA1862870856C6DAF5697CFB785E925520B'
Get-VoiceDependency 'ORT.txt' "$raw/microsoft/onnxruntime/main/LICENSE" '2F07C72751AED99790B8A4869CF2311DF85A860B22DED05FA22803587A48922C'
Get-VoiceDependency 'ZXING.txt' "$raw/zxing/zxing/zxing-3.5.3/LICENSE" '3F62881F0566227A24B12E5A754CC79F39AAA94883038E95C94812E1F50AF42F'
& tar.exe -xf "$Out\android.tar.bz2" -C $Out
if ($LASTEXITCODE) {throw 'Extraction failed'}
$hash=@{
    encoder='dd784973fc9d2fabb3b800d6dcd20fc3b0ca84f8e2415afe54b032878e447f4d'
    decoder='ed83454004d5bd16d831eaf00adcd181ed7734886aab6ef440f3ffa5aa3cfe3b'
    joiner='f79760052b87239e325f0567c752ad3130b30d92effb847d4307743c20c59a24'
    tokens='72316508d9119696145abc6f1f8cdc46287535c34e5ce7e595f845cb1499cf2e'
}
foreach ($k in $hash.Keys) {
    $inputName=if ($k -eq 'tokens') {'tokens.txt'} else {"$k-epoch-99-avg-1-chunk-16-left-64.int8.onnx"}
    $target=if ($k -eq 'tokens') {'tokens.txt'} else {"$k.onnx"}
    if ((Get-FileHash -LiteralPath "$Model\$inputName").Hash -ne $hash[$k]) {throw "Unexpected $k"}
    Copy-Item -LiteralPath "$Model\$inputName" -Destination "$Out\models\$target"
}
Copy-Item -LiteralPath "$PSScriptRoot\wake_tokens.txt" -Destination "$Out\models\keywords.txt"
Copy-Item -LiteralPath "$Out\silero_vad.onnx" -Destination "$Out\models"
$clang="$Sdk\ndk\$NdkVersion\toolchains\llvm\prebuilt\windows-x86_64\bin\clang.exe"
foreach ($abi in 'arm64-v8a','x86_64') {
    $arch=if ($abi -eq 'arm64-v8a') {'aarch64'} else {'x86_64'}
    $lib="$Out\jniLibs\$abi"
    & $clang "--target=$arch-linux-android26" -I $Out -O2 -shared -fPIC '-Wl,-z,max-page-size=16384' '-Wl,--no-undefined' -o "$lib\libgate80.so" "$PSScriptRoot\voice\gate.c" -L $lib -lsherpa-onnx-c-api
    if ($LASTEXITCODE) {throw "Failed to compile $abi"}
}
