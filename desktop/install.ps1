#requires -Version 5.1
<#
EasyDrop Windows 客户端安装：一个程序 EasyDrop.exe 同时负责
  - 接收：自动下载发给电脑的文件（后台运行 receiver.py）
  - 发送：屏幕边上的悬浮球 + 资源管理器右键「发到手机 / 发到 iPad」

最简单的用法：在 EasyDrop 设置页（https://你的域名/drop/setup/）点「复制安装命令」，
粘贴到 PowerShell 回车。命令会从你的服务器下载本脚本和客户端文件，不需要 Git。
Windows 自带的 PowerShell 5.1 和 PowerShell 7 都能运行；不需要管理员。

也可以在仓库里直接运行：
  desktop/install.ps1 -ServerUrl https://drop.example.com/drop -Token <PC_PULL_TOKEN> -SenderKey <SENDER_KEY>
  desktop/install.ps1 -Destination D:\收件      # 自定义保存位置（默认桌面\EasyDrop）
  desktop/install.ps1 -NoAutostart              # 不写开机自启（由其他工具负责启动时）
  desktop/install.ps1 -PortablePython           # 不用电脑上已有的 Python，改用便携版
  desktop/install.ps1 -Uninstall                # 卸载（保留已收到的文件）
#>
param(
    [string]$ServerUrl,
    [string]$Token,
    [string]$SenderKey,
    [string]$Destination,
    [string]$PythonPath,
    [string]$ConfigPath,
    [psobject]$Configuration,
    [switch]$PortablePython,
    [switch]$NoAutostart,
    [switch]$Uninstall
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # 5.1 的下载进度条会让下载慢很多
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
$utf8 = New-Object Text.UTF8Encoding $false
# 用用户目录而不是 LocalAppData：避免打包应用的路径重定向。
$installDir = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.easydrop'
$exe = Join-Path $installDir 'EasyDrop.exe'
$runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$verbs = @{ 'EasyDrop.Phone' = @('发到手机', 'phone'); 'EasyDrop.iPad' = @('发到 iPad', 'ipad') }
$legacyTask = 'EasyDrop-PC-Receiver'   # 旧版单独的接收计划任务
$clientFiles = 'build-sender.ps1', 'EasyDrop.cs', 'receiver.py', 'notifications.py', 'clipboard.py'
$portableVersion = '3.12.10'

function Step($text) { Write-Host "==> $text" -ForegroundColor Cyan }

function Stop-EasyDrop {
    Get-Process EasyDrop -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe } | Stop-Process -Force
    # 计划任务是全机共享的：只清理属于当前用户的旧任务，不碰同一台电脑上其他用户的
    $old = Get-ScheduledTask -TaskName $legacyTask -ErrorAction SilentlyContinue
    if ($old -and ($old.Principal.UserId -replace '^.*\\', '') -eq $env:USERNAME) {
        try {
            Stop-ScheduledTask -TaskName $legacyTask
            Unregister-ScheduledTask -TaskName $legacyTask -Confirm:$false
        } catch {
            Write-Warning "旧版计划任务 $legacyTask 没能删除（$($_.Exception.Message)），不影响使用，可在「任务计划程序」里手动删除。"
        }
    }
    # 结束是异步的，等旧接收程序释放锁文件
    $script = Join-Path $installDir 'receiver.py'
    for ($i = 0; $i -lt 40; $i++) {
        $left = @(Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*.exe' -and $_.CommandLine -and $_.CommandLine.Contains($script) })
        if (-not $left) { return }
        if ($i -eq 20) { $left | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue } }
        Start-Sleep -Milliseconds 250
    }
    throw '旧的接收程序没有退出，请稍后重试。'
}

function Remove-Verbs {
    # 注意：键名 "*" 会被 PowerShell 当成通配符，这里一律用 .NET 注册表 API
    foreach ($root in '*', 'Directory') {
        foreach ($v in $verbs.Keys) { [Microsoft.Win32.Registry]::CurrentUser.DeleteSubKeyTree("Software\Classes\$root\shell\$v", $false) }
    }
}

function Write-Utf8($path, $text) { [IO.File]::WriteAllText($path, $text, $utf8) }

# 便携版 Python：官方 embeddable 包，解压到 .easydrop\python，不写注册表、不改 PATH
function Install-PortablePython {
    $dir = Join-Path $installDir 'python'
    $pyw = Join-Path $dir 'pythonw.exe'
    if (-not (Test-Path $pyw)) {
        Step "下载便携版 Python $portableVersion（约 10 MB）"
        $zip = Join-Path $env:TEMP "easydrop-python-$portableVersion.zip"
        Invoke-WebRequest "https://www.python.org/ftp/python/$portableVersion/python-$portableVersion-embed-amd64.zip" -OutFile $zip -UseBasicParsing
        Expand-Archive $zip -DestinationPath $dir -Force
        Remove-Item $zip
    }
    # ._pth 决定模块搜索路径：加上程序目录，receiver.py 才能导入旁边的模块和 PIL
    $pth = Get-ChildItem $dir -Filter 'python*._pth' | Select-Object -First 1
    $lines = @(Get-Content $pth.FullName)
    if ($lines -notcontains '..') { Write-Utf8 $pth.FullName ((@($lines) + '..') -join "`r`n") }
    return (Join-Path $dir 'python.exe')
}

# 图片解码器 Pillow：用于把收到的图片放进剪贴板。只装进程序目录，不碰全局 Python 环境。
function Install-Pillow($python) {
    if (Test-Path (Join-Path $installDir 'PIL\Image.py')) { return }
    Step '安装图片解码器 Pillow'
    $tag = 'cp' + ((& $python -c 'import sys; print(sys.version_info[0], sys.version_info[1])').Trim() -replace ' ', '')
    try {
        $release = Invoke-RestMethod 'https://pypi.org/pypi/pillow/json'
        $wheel = $release.urls | Where-Object { $_.filename -like "*-$tag-$tag-win_amd64.whl" } | Select-Object -First 1
        if (-not $wheel) { throw "没有适合 $tag 的安装包" }
        $file = Join-Path $env:TEMP $wheel.filename
        Invoke-WebRequest $wheel.url -OutFile $file -UseBasicParsing
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        $archive = [IO.Compression.ZipFile]::OpenRead($file)
        try {
            foreach ($entry in $archive.Entries) {
                if (-not $entry.FullName.StartsWith('PIL/') -or $entry.FullName.EndsWith('/')) { continue }
                $target = Join-Path $installDir ($entry.FullName -replace '/', '\')
                New-Item -ItemType Directory -Force (Split-Path $target) | Out-Null
                [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $target, $true)
            }
        } finally { $archive.Dispose(); Remove-Item $file -ErrorAction SilentlyContinue }
    } catch {
        Write-Warning "图片解码器没装上（$($_.Exception.Message)）：收到的图片照常保存，只是不会自动放进剪贴板。"
    }
}

if ($Uninstall) {
    Stop-EasyDrop
    Remove-Verbs
    Remove-ItemProperty $runKey -Name EasyDrop -ErrorAction SilentlyContinue
    Remove-Item 'HKCU:\Software\EasyDrop' -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item $installDir -Recurse -Force -ErrorAction SilentlyContinue
    Write-Output '已卸载 EasyDrop。已收到的文件保留在原来的文件夹里。'
    return
}

New-Item -ItemType Directory -Path $installDir -Force | Out-Null
# 凭据只留在当前用户目录里，只有本人和 SYSTEM 能读。
# 用 icacls 而不是 Set-Acl：5.1 的 Set-Acl 会连审计设置（SACL）一起写，普通权限下报缺少 SeSecurityPrivilege。
# 用 SID 指定账户，不受系统语言影响；S-1-5-18 是 SYSTEM。
$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
& icacls.exe $installDir /inheritance:r /grant:r "*${sid}:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" | Out-Null
if ($LASTEXITCODE -ne 0) { throw "设置 $installDir 的访问权限失败（icacls 返回 $LASTEXITCODE）" }

# ---------- 配置 ----------
$receiverConfig = Join-Path $installDir 'receiver.json'
$senderConfig = Join-Path $installDir 'sender.conf'
# 重新安装或升级时沿用原来的保存位置等设置
$previous = if (Test-Path $receiverConfig) { Get-Content -LiteralPath $receiverConfig -Raw -Encoding UTF8 | ConvertFrom-Json } else { $null }
if ($Configuration) { $config = $Configuration }
elseif ($ConfigPath) { $config = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json }
elseif ($ServerUrl -and $Token) { $config = [PSCustomObject]@{ server_url = $ServerUrl.TrimEnd('/'); token = $Token } }
elseif ($previous) { $config = $previous }   # 重新安装：沿用
else {
    $ServerUrl = Read-Host '服务地址（包含 /drop），例如 https://drop.example.com/drop'
    $secure = Read-Host '电脑接收令牌 PC_PULL_TOKEN' -AsSecureString
    $config = [PSCustomObject]@{ server_url = $ServerUrl.TrimEnd('/'); token = (New-Object PSCredential 'x', $secure).GetNetworkCredential().Password }
}
$serverBase = $config.server_url.TrimEnd('/')
if (-not $SenderKey -and -not (Test-Path $senderConfig) -and -not $Token) {
    $secure = Read-Host '电脑发送密钥 SENDER_KEY（直接回车跳过，只装接收）' -AsSecureString
    $SenderKey = (New-Object PSCredential 'x', $secure).GetNetworkCredential().Password
}
if (-not $Destination) {
    $Destination = if ($config.destination) { $config.destination }
                   elseif ($previous -and $previous.destination) { $previous.destination }
                   else { Join-Path ([Environment]::GetFolderPath('Desktop')) 'EasyDrop' }
}
New-Item -ItemType Directory -Path $Destination -Force | Out-Null

# ---------- 客户端文件：在仓库里就用仓库的，否则（设置页的一键命令）从服务器下载 ----------
if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot 'EasyDrop.cs'))) {
    $source = $PSScriptRoot
} else {
    Step "从 $serverBase 下载客户端"
    $source = Join-Path $env:TEMP ('easydrop-setup-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
    New-Item -ItemType Directory -Force $source | Out-Null
    foreach ($f in $clientFiles) {
        Invoke-WebRequest "$serverBase/setup/client/$f" -OutFile (Join-Path $source $f) -UseBasicParsing
    }
}

# ---------- Python（接收程序用） ----------
if (-not $PythonPath -and -not $PortablePython) {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        # 5.1 在 Stop 模式下会把外部程序的错误输出当成异常，这里临时放宽
        $ErrorActionPreference = 'Continue'
        # 传给 Python 的代码里不要用双引号：5.1 传参给外部程序时会把双引号吞掉
        $found = & py -3 -c 'import sys; print(sys.executable if sys.version_info >= (3, 11) else str())' 2>$null
        $ok = $LASTEXITCODE -eq 0
        $ErrorActionPreference = 'Stop'
        if ($ok -and $found) { $PythonPath = "$found".Trim() }
    }
}
if (-not $PythonPath) { $PythonPath = Install-PortablePython }
$pythonw = Join-Path (Split-Path -Parent $PythonPath) 'pythonw.exe'
if (-not (Test-Path -LiteralPath $pythonw)) { throw "找不到 pythonw.exe：$pythonw" }

# ---------- 编译 EasyDrop.exe（Windows 自带的 .NET Framework 编译器） ----------
Step '编译 EasyDrop.exe'
& (Join-Path $source 'build-sender.ps1') | Out-Null
$built = Join-Path $source 'build\EasyDrop.exe'

# ---------- 写入 ----------
Step '安装'
Stop-EasyDrop
foreach ($f in 'receiver.py', 'notifications.py', 'clipboard.py') { Copy-Item -LiteralPath (Join-Path $source $f) -Destination $installDir -Force }
Copy-Item -LiteralPath $built -Destination $exe -Force
$config | Add-Member -NotePropertyName server_url -NotePropertyValue $serverBase -Force
$config | Add-Member -NotePropertyName destination -NotePropertyValue $Destination -Force
$config | Add-Member -NotePropertyName poll_seconds -NotePropertyValue 2 -Force
$config | Add-Member -NotePropertyName pythonw -NotePropertyValue $pythonw -Force
Write-Utf8 $receiverConfig ($config | ConvertTo-Json)
if ($SenderKey) { Write-Utf8 $senderConfig ($serverBase + "`r`n" + $SenderKey + "`r`n") }
Install-Pillow $PythonPath
if ($source -ne $PSScriptRoot) { Remove-Item $source -Recurse -Force -ErrorAction SilentlyContinue }

# 资源管理器右键菜单（文件和文件夹）
Remove-Verbs
if (Test-Path $senderConfig) {
    foreach ($root in '*', 'Directory') {
        foreach ($v in $verbs.Keys) {
            $k = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey("Software\Classes\$root\shell\$v")
            $k.SetValue('', $verbs[$v][0]); $k.SetValue('Icon', "`"$exe`",0"); $k.SetValue('MultiSelectModel', 'Player')
            $c = $k.CreateSubKey('command'); $c.SetValue('', "`"$exe`" send $($verbs[$v][1]) `"%1`""); $c.Close(); $k.Close()
        }
    }
}
if ($NoAutostart) { Remove-ItemProperty $runKey -Name EasyDrop -ErrorAction SilentlyContinue }
else { Set-ItemProperty $runKey -Name EasyDrop -Value "`"$exe`"" }

Start-Process $exe -WorkingDirectory $installDir
Start-Sleep -Seconds 4
$running = Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*.exe' -and $_.CommandLine -and $_.CommandLine.Contains((Join-Path $installDir 'receiver.py')) }
Write-Output ''
if (-not $running) { Write-Warning "接收程序没有启动，请查看 $installDir\receiver.log 和 easydrop.log。" }
Write-Output "EasyDrop 安装完成。"
Write-Output "  收到的文件保存到：$Destination"
if (Test-Path $senderConfig) { Write-Output '  发送：复制后点屏幕边上的悬浮球，或在资源管理器里右键「发到手机 / 发到 iPad」。' }
else { Write-Output '  未配置发送密钥，只装了接收。以后带 -SenderKey 重新运行即可启用发送。' }
if (-not $NoAutostart) { Write-Output '  已设为登录 Windows 后自动运行。' }
