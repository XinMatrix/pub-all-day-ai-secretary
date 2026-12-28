param([Parameter(Mandatory)][string]$Work, [string]$Sdk=$env:ANDROID_HOME, [string]$CodecDir="$Work\codec", [string]$VoiceDir="$Work\voice")
$ErrorActionPreference='Stop'
$bt=Join-Path $Sdk 'build-tools\35.0.0'
$platform=Join-Path $Sdk 'platforms\android-35\android.jar'
$src=$PSScriptRoot
$Work=[IO.Path]::GetFullPath($Work)
if (!(Test-Path "$Work\assets\peer.der")) { throw 'Run phone/identity.py with the working directory and LAN address first' }
function Invoke-BuildTool($Program, [string[]]$Options) {
  & $Program @Options
  if ($LASTEXITCODE -ne 0) { throw "Build failed: $Program" }
}
# Optional private route. Keep the endpoint outside the public source tree.
$relayFile=Join-Path $Work 'assets\default-relay'
if (Test-Path -LiteralPath $relayFile) {
  $endpoint=[IO.File]::ReadAllText($relayFile,[Text.Encoding]::ASCII).Trim()
  if ($endpoint -cnotmatch '^([A-Za-z0-9-]+[.])*[A-Za-z0-9-]+:([1-9][0-9]{0,4})$' -or
      $endpoint.Length -gt 259 -or [int]$Matches[2] -gt 65535) {throw 'Invalid default-relay, expected host:port without a URL or credentials'}
}
$build=Join-Path $Work ('build-'+[Guid]::NewGuid().ToString('N').Substring(0,8))
New-Item -ItemType Directory -Path "$build\classes","$build\dex" | Out-Null
$env:TEMP=$build
$env:TMP=$build
$env:ANDROID_USER_HOME=Join-Path $Work 'sdk-user'
$env:ANDROID_SDK_HOME=$Work
$ks=Join-Path $Work 'lab.p12'
$passfile=Join-Path $Work 'local-password'
if (!(Test-Path $ks)) {
  if (Test-Path $passfile) {throw 'Check missing keystore before replacing a password'}
  $pass=[Convert]::ToBase64String([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
  [IO.File]::WriteAllText($passfile,$pass)
  Invoke-BuildTool 'keytool' @('-genkeypair','-keystore',$ks,'-storepass:file',$passfile,'-alias','lab','-keyalg','RSA','-keysize','3072','-validity','3650','-dname','CN=Secretary Local Test','-storetype','PKCS12')
}
Copy-Item -LiteralPath "$src\res" -Destination "$build\res" -Recurse
Invoke-BuildTool "$bt\aapt2.exe" @('compile','--dir',"$build\res",'-o',"$build\resources.zip")
Invoke-BuildTool "$bt\aapt2.exe" @('link','-o',"$build\base.apk",'-I',$platform,'--manifest',"$src\AndroidManifest.xml",'-A',"$Work\assets","$build\resources.zip")
Invoke-BuildTool 'javac' @('-encoding','UTF-8','-classpath',"$VoiceDir\qr.jar",'-source','8','-target','8','-bootclasspath',"$bt\core-lambda-stubs.jar;$platform",'-d',"$build\classes","$src\Main.java","$src\ChatTime.java","$src\MyVoice.java","$src\SourceLink.java","$src\MemoriesPage.java","$src\PcMemoriesPage.java","$src\PcDocumentsPage.java","$src\Headset.java","$src\BoardGatt.java","$src\HeadsetWire.java","$src\HeadsetCodec.java","$src\HeadsetSound.java","$src\HeadsetInput.java","$src\InitialSetup.java","$src\HeadsetStandby.java","$src\LiveHeadset.java","$src\SettingsMenu.java","$src\Updater.java","$src\UpdateFile.java","$src\Today.java","$src\LinkCamera.java","$src\Mic.java","$src\VoiceCodec.java","$src\LocalVoice.java","$src\AudioLink.java","$src\OfflineAudio.java","$src\SpeechGate.java","$src\WakeTone.java","$src\BargeGate.java","$src\LocalPage.java","$src\Info.java","$src\PhoneData.java","$src\PhoneActions.java","$src\DeviceData.java","$src\Notes.java","$src\NoteStore.java","$src\Peer.java","$src\RelayRoute.java","$src\Sync.java","$src\VoiceLight.java","$src\WakeEdge.java","$src\SpeechLog.java","$src\SpeakerBook.java","$src\Preflight.java","$src\Reminder.java","$src\Conditions.java","$src\Journey.java","$src\FollowUp.java","$src\OfflineControl.java","$src\Memories.java","$src\Schedule.java","$src\ChatText.java","$src\Agenda.java","$src\Assistant.java","$src\Tasks.java","$src\Recall.java","$src\Inbox.java","$src\WechatNotice.java","$src\MediaGuard.java")
Invoke-BuildTool 'jar' @('cf',"$build\classes.jar",'-C',"$build\classes",'.')
Invoke-BuildTool 'java' @('-cp',"$bt\lib\d8.jar",'com.android.tools.r8.D8','--min-api','26','--lib',$platform,'--output',"$build\dex","$build\classes.jar","$VoiceDir\qr.jar")
# Package only the pinned runtime libraries and their redistribution notice.
$files=@('classes.dex','assets/OPUS-LICENSE.txt')
New-Item -ItemType Directory -Path "$build\dex\assets" | Out-Null
Copy-Item -LiteralPath "$CodecDir\OPUS-LICENSE.txt" -Destination "$build\dex\assets"
New-Item -ItemType Directory -Path "$build\dex\assets\models" | Out-Null
foreach ($name in 'encoder.onnx','decoder.onnx','joiner.onnx','tokens.txt','silero_vad.onnx','keywords.txt') {
  Copy-Item -LiteralPath "$VoiceDir\models\$name" -Destination "$build\dex\assets\models"
  $files+="assets/models/$name"
}
New-Item -ItemType Directory -Path "$build\dex\assets\asr"|Out-Null
foreach ($name in 'tokens.txt','model.int8.onnx') {
  Copy-Item -LiteralPath "$VoiceDir\asr\$name" -Destination "$build\dex\assets\asr"
  $files+="assets/asr/$name"
}
foreach ($name in 'SHERPA.txt','ORT.txt','ZXING.txt','SILERO.txt') {
  Copy-Item -LiteralPath "$VoiceDir\$name" -Destination "$build\dex\assets"
  $files+="assets/$name"
}
foreach ($abi in 'arm64-v8a','x86_64') {
  $name="lib/$abi/libvoice80.so"
  if (Test-Path -LiteralPath "$CodecDir\$name") {
    New-Item -ItemType Directory -Path "$build\dex\lib\$abi" | Out-Null
    Copy-Item -LiteralPath "$CodecDir\$name" -Destination "$build\dex\lib\$abi"
    $files+=$name
    foreach ($so in 'libgate80.so','libsherpa-onnx-c-api.so','libonnxruntime.so') {
      Copy-Item -LiteralPath "$VoiceDir\jniLibs\$abi\$so" -Destination "$build\dex\lib\$abi"
      $files+="lib/$abi/$so"
    }
  }
}
if (!($files -like 'lib/*')) { throw 'Run build-codec.ps1 first' }
Push-Location "$build\dex"
try { Invoke-BuildTool "$bt\aapt.exe" (@('add',"$build\base.apk")+$files) } finally { Pop-Location }
Invoke-BuildTool "$bt\zipalign.exe" @('-f','4',"$build\base.apk","$build\aligned.apk")
Invoke-BuildTool 'java' @('-jar',"$bt\lib\apksigner.jar",'sign','--ks',$ks,'--ks-pass',"file:$passfile",'--out',"$build\Secretary.apk","$build\aligned.apk")
Invoke-BuildTool 'java' @('-jar',"$bt\lib\apksigner.jar",'verify','--verbose',"$build\Secretary.apk")
Copy-Item -LiteralPath "$build\Secretary.apk" -Destination "$Work\Secretary.apk"
$hash=(Get-FileHash -LiteralPath "$Work\Secretary.apk").Hash
[xml]$manifest=Get-Content -LiteralPath "$src\AndroidManifest.xml" -Raw -Encoding UTF8
$version=@{
  package=[string]$manifest.manifest.package
  code=[int]$manifest.manifest.versionCode
  name=[string]$manifest.manifest.versionName
  size=(Get-Item -LiteralPath "$Work\Secretary.apk").Length
  sha256=$hash.ToLowerInvariant()
}
$version | ConvertTo-Json -Compress | Set-Content -LiteralPath "$Work\Secretary.update.json" -Encoding utf8
$hash
