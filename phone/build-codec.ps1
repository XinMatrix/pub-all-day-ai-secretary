# Run with PowerShell 7. Build outside the checkout, using the official release tarball.
param([Parameter(Mandatory)][string]$Out, [string]$Sdk=$env:ANDROID_HOME,
      [string]$NdkVersion='28.2.13676358', [string]$CMakeVersion='3.30.4',
      [ValidateSet('windows','arm64-v8a','x86_64','armeabi-v7a')][string[]]$Target=@('windows','arm64-v8a','x86_64'))
$ErrorActionPreference='Stop'
$root=[IO.Path]::GetFullPath($Out)
New-Item -ItemType Directory -Path $root -Force | Out-Null
$env:TEMP=$root
$env:TMP=$root
$cmake="$Sdk\cmake\$CMakeVersion\bin\cmake.exe"
$ninja="$Sdk\cmake\$CMakeVersion\bin\ninja.exe"
$src="$root\opus-1.6.1"
$file="$src.tar.gz"
$expected='6ffcb593207be92584df15b32466ed64bbec99109f007c82205f0194572411a1'
if (!(Test-Path -LiteralPath $file)) {
    Invoke-WebRequest 'https://downloads.xiph.org/releases/opus/opus-1.6.1.tar.gz' -OutFile $file
}
if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $expected) { throw 'Unexpected Opus source hash' }
if (!(Test-Path "$src\CMakeLists.txt")) {
    & tar.exe -xf $file -C $root
    if ($LASTEXITCODE) {throw 'Extract failed'}
}
Copy-Item -LiteralPath "$src\COPYING" -Destination "$root\OPUS-LICENSE.txt"
$common=@('-G','Ninja',"-DCMAKE_MAKE_PROGRAM=$ninja",'-DCMAKE_BUILD_TYPE=Release',
          '-DOPUS_BUILD_TESTING=OFF','-DOPUS_BUILD_PROGRAMS=OFF','-DOPUS_HARDENING=ON')
foreach ($abi in $Target) {
    $build="$root\build-$abi"
    if ($abi -eq 'windows') {
        if (!(Get-Command cl.exe -ErrorAction SilentlyContinue)) {
            $vswhere=Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Microsoft Visual Studio\Installer\vswhere.exe'
            $vs=& $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
            if (!$vs) {throw 'Use a Visual Studio x64 developer shell'}
            & "$vs\Common7\Tools\Launch-VsDevShell.ps1" -Arch amd64 -HostArch amd64 -SkipAutomaticLocation
        }
        & $cmake -S $src -B $build @common '-DOPUS_BUILD_SHARED_LIBRARY=ON'
    } else {
        $toolchain="$Sdk\ndk\$NdkVersion\build\cmake\android.toolchain.cmake"
        $jni="$root\jni"
        New-Item -ItemType Directory -Path $jni -Force | Out-Null
        Copy-Item -LiteralPath "$PSScriptRoot\codec\CMakeLists.txt","$PSScriptRoot\codec\voice.c" -Destination $jni
        & $cmake -S $jni -B $build @common "-DCMAKE_TOOLCHAIN_FILE=$toolchain" "-DANDROID_ABI=$abi" '-DANDROID_PLATFORM=android-26'
    }
    if ($LASTEXITCODE) {throw "Configuration failed for $abi"}
    & $cmake --build $build --parallel 6
    if ($LASTEXITCODE) {throw "Compilation failed for $abi"}
    if ($abi -eq 'windows') {
        Copy-Item -LiteralPath "$build\opus.dll" -Destination $root
    } else {
        New-Item -ItemType Directory -Path "$root\lib\$abi" -Force | Out-Null
        Copy-Item -LiteralPath "$build\libvoice80.so" -Destination "$root\lib\$abi"
    }
}
