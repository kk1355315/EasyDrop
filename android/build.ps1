$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $true
# 需要 JDK 17+ 和 Android SDK（build-tools + platform）。路径可用环境变量覆盖：
#   JAVA_HOME、ANDROID_HOME（默认 %LOCALAPPDATA%\Android\Sdk）
if (-not $env:JAVA_HOME -and -not (Get-Command javac -ErrorAction SilentlyContinue)) { throw '找不到 JDK：请安装 JDK 17+ 并设置 JAVA_HOME' }
if ($env:JAVA_HOME) { $env:Path = "$env:JAVA_HOME\bin;$env:Path" }
$sdk = if ($env:ANDROID_HOME) { $env:ANDROID_HOME } else { "$env:LOCALAPPDATA\Android\Sdk" }
$bt = (Get-ChildItem "$sdk\build-tools" -Directory | Sort-Object { [version]($_.Name -replace '-.*') } | Select-Object -Last 1).FullName
$jar = (Get-ChildItem "$sdk\platforms\*\android.jar" | Sort-Object FullName | Select-Object -Last 1).FullName
if (-not $bt -or -not $jar) { throw "Android SDK 不完整：$sdk" }
$root=Split-Path $PSScriptRoot
$work="$root\.local\apk"
New-Item -ItemType Directory -Force "$work\res\drawable","$work\classes","$root\.local\packages" | Out-Null
Copy-Item "$root\app\static\icon-192.png" "$work\res\drawable\icon.png" -Force
Push-Location $work
try {
& "$bt\aapt2.exe" compile --dir res -o res.zip
& "$bt\aapt2.exe" link -o unsigned.apk -I $jar --manifest "$PSScriptRoot\AndroidManifest.xml" res.zip
$files=(Get-ChildItem $PSScriptRoot -Filter *.java).FullName
javac -encoding UTF-8 -source 8 -target 8 -bootclasspath "$jar;$bt\core-lambda-stubs.jar" -Xlint:-options -d classes @files
jar cf code.jar -C classes .
java -cp "$bt\lib\d8.jar" com.android.tools.r8.D8 --min-api 29 --lib $jar --output . code.jar
& "$bt\aapt.exe" add unsigned.apk classes.dex
& "$bt\zipalign.exe" -f 4 unsigned.apk aligned.apk
# 签名证书在第一次构建时生成，放在用户目录（不进仓库）。换证书会导致手机上无法覆盖安装。
$keys="$HOME\.easydrop"
$store="$keys\android-release.p12"
if(!(Test-Path $store)){
    $env:ED_PASS=[Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
    Set-Content "$keys\android-signing.key" $env:ED_PASS -NoNewline
    keytool -genkeypair -keystore $store -storepass:env ED_PASS -alias easydrop -keyalg RSA -keysize 3072 -validity 10000 -dname "CN=EasyDrop"
}
$env:ED_PASS=Get-Content "$keys\android-signing.key" -Raw
$out="$root\.local\packages\EasyDrop.apk"
java -jar "$bt\lib\apksigner.jar" sign --ks $store --ks-pass env:ED_PASS --out $out aligned.apk
java -jar "$bt\lib\apksigner.jar" verify --verbose $out
} finally { Remove-Item Env:ED_PASS -ErrorAction SilentlyContinue; Pop-Location }

