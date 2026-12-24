param([Parameter(Mandatory)][string]$Work, [string]$Sdk=$env:ANDROID_HOME, [string]$CodecDir="$Work\codec")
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
Invoke-BuildTool "$bt\aapt2.exe" @('link','-o',"$build\base.apk",'-I',$platform,'--manifest',"$src\AndroidManifest.xml",'-A',"$Work\assets")
Invoke-BuildTool 'javac' @('-encoding','UTF-8','-source','8','-target','8','-bootclasspath',"$bt\core-lambda-stubs.jar;$platform",'-d',"$build\classes","$src\Main.java","$src\Mic.java","$src\VoiceCodec.java","$src\WakeTone.java","$src\BargeGate.java","$src\LocalPage.java","$src\Info.java","$src\Notes.java","$src\NoteStore.java","$src\Peer.java","$src\Sync.java","$src\VoiceLight.java","$src\Preflight.java","$src\Reminder.java","$src\Assistant.java","$src\Tasks.java","$src\Recall.java","$src\Inbox.java")
Invoke-BuildTool 'jar' @('cf',"$build\classes.jar",'-C',"$build\classes",'.')
Invoke-BuildTool 'java' @('-cp',"$bt\lib\d8.jar",'com.android.tools.r8.D8','--min-api','26','--lib',$platform,'--output',"$build\dex","$build\classes.jar")
# Package only the pinned runtime libraries and their redistribution notice.
$files=@('classes.dex','assets/OPUS-LICENSE.txt')
New-Item -ItemType Directory -Path "$build\dex\assets" | Out-Null
Copy-Item -LiteralPath "$CodecDir\OPUS-LICENSE.txt" -Destination "$build\dex\assets"
foreach ($abi in 'arm64-v8a','x86_64','armeabi-v7a') {
  $name="lib/$abi/libvoice80.so"
  if (Test-Path -LiteralPath "$CodecDir\$name") {
    New-Item -ItemType Directory -Path "$build\dex\lib\$abi" | Out-Null
    Copy-Item -LiteralPath "$CodecDir\$name" -Destination "$build\dex\lib\$abi"
    $files+=$name
  }
}
if ($files.Count -eq 2) { throw 'Run build-codec.ps1 first' }
Push-Location "$build\dex"
try { Invoke-BuildTool "$bt\aapt.exe" (@('add',"$build\base.apk")+$files) } finally { Pop-Location }
Invoke-BuildTool "$bt\zipalign.exe" @('-f','4',"$build\base.apk","$build\aligned.apk")
Invoke-BuildTool 'java' @('-jar',"$bt\lib\apksigner.jar",'sign','--ks',$ks,'--ks-pass',"file:$passfile",'--out',"$build\Secretary.apk","$build\aligned.apk")
Invoke-BuildTool 'java' @('-jar',"$bt\lib\apksigner.jar",'verify','--verbose',"$build\Secretary.apk")
Copy-Item -LiteralPath "$build\Secretary.apk" -Destination "$Work\Secretary.apk"
Get-FileHash -LiteralPath "$Work\Secretary.apk" | Select-Object -ExpandProperty Hash
