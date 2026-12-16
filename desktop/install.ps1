#requires -Version 7.0
<#
EasyDrop Windows 客户端安装：一个程序 EasyDrop.exe 同时负责
  - 接收：自动下载发给电脑的文件（后台运行 receiver.py）
  - 发送：屏幕边上的悬浮球 + 资源管理器右键「发到手机 / 发到 iPad」

用法（PowerShell 7，以要使用 EasyDrop 的桌面用户运行）：
  desktop/install.ps1                                   # 交互式询问
  desktop/install.ps1 -ServerUrl https://drop.example.com/drop -Token <PC_PULL_TOKEN> -SenderKey <电脑发送密钥>
  desktop/install.ps1 -Destination D:\收件              # 自定义保存位置（默认桌面\EasyDrop）
  desktop/install.ps1 -NoAutostart                      # 不写开机自启（由其他工具负责启动时）
  desktop/install.ps1 -Uninstall                        # 卸载（保留已收到的文件）
令牌和密钥在服务器上运行 deploy/enable-pc.sh 获取。
#>
param(
    [string]$ServerUrl,
    [string]$Token,
    [string]$SenderKey,
    [string]$Destination,
    [string]$PythonPath,
    [string]$ConfigPath,
    [psobject]$Configuration,
    [switch]$NoAutostart,
    [switch]$Uninstall
)
$ErrorActionPreference = 'Stop'
# 用用户目录而不是 LocalAppData：避免打包应用的路径重定向。
$installDir = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.easydrop'
$exe = Join-Path $installDir 'EasyDrop.exe'
$runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$verbs = @{ 'EasyDrop.Phone' = @('发到手机', 'phone'); 'EasyDrop.iPad' = @('发到 iPad', 'ipad') }
$legacyTask = 'EasyDrop-PC-Receiver'   # 旧版单独的接收计划任务

function Stop-EasyDrop {
    Get-Process EasyDrop -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe } | Stop-Process -Force
    if (Get-ScheduledTask -TaskName $legacyTask -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $legacyTask
        Unregister-ScheduledTask -TaskName $legacyTask -Confirm:$false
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
$identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$acl = [Security.AccessControl.DirectorySecurity]::new()
$acl.SetAccessRuleProtection($true, $false)
foreach ($account in @($identity, 'NT AUTHORITY\SYSTEM')) {
    $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($account, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow'))
}
[IO.FileSystemAclExtensions]::SetAccessControl([IO.DirectoryInfo]::new($installDir), $acl)

# ---------- 配置 ----------
$receiverConfig = Join-Path $installDir 'receiver.json'
$senderConfig = Join-Path $installDir 'sender.conf'
if ($Configuration) { $config = $Configuration }
elseif ($ConfigPath) { $config = Get-Content -LiteralPath $ConfigPath -Raw | ConvertFrom-Json }
elseif ($ServerUrl -and $Token) { $config = [PSCustomObject]@{ server_url = $ServerUrl.TrimEnd('/'); token = $Token } }
elseif (Test-Path $receiverConfig) { $config = Get-Content -LiteralPath $receiverConfig -Raw | ConvertFrom-Json }   # 重新安装：沿用
else {
    $ServerUrl = Read-Host '服务地址（包含 /drop），例如 https://drop.example.com/drop'
    $secure = Read-Host '电脑接收令牌 PC_PULL_TOKEN' -AsSecureString
    $config = [PSCustomObject]@{ server_url = $ServerUrl.TrimEnd('/'); token = [PSCredential]::new('x', $secure).GetNetworkCredential().Password }
}
if (-not $SenderKey -and -not (Test-Path $senderConfig)) {
    $secure = Read-Host '电脑发送密钥（deploy/enable-pc.sh 输出的 SENDER_KEY；直接回车跳过，只装接收）' -AsSecureString
    $SenderKey = [PSCredential]::new('x', $secure).GetNetworkCredential().Password
}
if (-not $Destination) { $Destination = if ($config.destination) { $config.destination } else { Join-Path ([Environment]::GetFolderPath('Desktop')) 'EasyDrop' } }
New-Item -ItemType Directory -Path $Destination -Force | Out-Null

# ---------- Python（接收程序用） ----------
if (-not $PythonPath) {
    $PythonPath = (& py -3 -c 'import sys; print(sys.executable)').Trim()
    if ($LASTEXITCODE -ne 0) { throw '请先安装 Python 3.11 或更新版本。' }
}
$pythonw = Join-Path (Split-Path -Parent $PythonPath) 'pythonw.exe'
if (-not (Test-Path -LiteralPath $pythonw)) { throw "找不到 pythonw.exe：$pythonw" }

# ---------- 编译发送端 ----------
$built = Join-Path $PSScriptRoot 'build\EasyDrop.exe'
if (-not (Test-Path $built) -or (Get-Item $built).LastWriteTime -lt (Get-Item (Join-Path $PSScriptRoot 'EasyDrop.cs')).LastWriteTime) {
    & (Join-Path $PSScriptRoot 'build-sender.ps1') | Out-Null
}

# ---------- 写入 ----------
Stop-EasyDrop
foreach ($f in 'receiver.py', 'notifications.py', 'clipboard.py') { Copy-Item -LiteralPath (Join-Path $PSScriptRoot $f) -Destination $installDir -Force }
Copy-Item -LiteralPath $built -Destination $exe -Force
$config | Add-Member -NotePropertyName destination -NotePropertyValue $Destination -Force
$config | Add-Member -NotePropertyName poll_seconds -NotePropertyValue 2 -Force
$config | Add-Member -NotePropertyName pythonw -NotePropertyValue $pythonw -Force
$config | ConvertTo-Json | Set-Content -LiteralPath $receiverConfig -Encoding utf8
if ($SenderKey) { Set-Content -LiteralPath $senderConfig -Value @($config.server_url.TrimEnd('/'), $SenderKey) -Encoding utf8NoBOM }

# 图片解码器装进程序目录，不碰全局 Python 环境
if (-not (Test-Path -LiteralPath (Join-Path $installDir 'PIL\Image.py'))) {
    if (Get-Command uv -ErrorAction SilentlyContinue) { & uv pip install --python $PythonPath --target $installDir --only-binary :all: Pillow }
    else { & $PythonPath -m pip install --target $installDir --only-binary :all: Pillow }
    if ($LASTEXITCODE -ne 0) { Write-Warning '图片解码器未安装，收到的图片不会自动复制到剪贴板。' }
}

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

Start-Process $exe
Start-Sleep -Seconds 3
$running = Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*.exe' -and $_.CommandLine -and $_.CommandLine.Contains((Join-Path $installDir 'receiver.py')) }
if (-not $running) { Write-Warning "接收程序没有启动，请查看 $installDir\receiver.log 和 easydrop.log。" }
Write-Output "已安装 EasyDrop：$exe"
Write-Output "收到的文件保存到：$Destination"
if (Test-Path $senderConfig) { Write-Output '发送：复制后点屏幕边上的悬浮球，或在资源管理器里右键「发到手机 / 发到 iPad」。' }
else { Write-Output '未配置发送密钥，只装了接收。以后带 -SenderKey 重新运行即可启用发送。' }
if (-not $NoAutostart) { Write-Output '已设为登录 Windows 后自动运行。' }
