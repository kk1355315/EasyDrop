# EasyDrop

自托管的跨设备投递服务：**安卓手机、iPad、Windows 电脑三端互传**文件、照片和文字。

- 用各设备原生的入口发送：安卓和 iPad 用系统分享菜单，电脑用悬浮球或资源管理器右键。
- 接收端自动保存，不用打开网页：电脑和安卓后台自动下载，iPad 由邮件自动化唤醒快捷指令。文字直接进剪贴板。
- 文件只经过你自己的服务器，校验后确认收到即删除，未接收的按时过期（默认 48 小时）。
- 服务端是一个 FastAPI + SQLite 的 Docker 容器，提供 Ubuntu/Debian 一键部署脚本（Docker、Nginx、HTTPS 证书全自动）。

| 从 ↓ 发到 → | 手机 | iPad | 电脑 |
|---|---|---|---|
| 安卓手机 | — | 分享菜单「发到 iPad」 | 分享菜单「发到电脑」 |
| iPad | 分享菜单「发到手机」 | — | 分享菜单「发到电脑」 |
| Windows 电脑 | 悬浮球 / 右键「发到手机」 | 悬浮球 / 右键「发到 iPad」 | — |

| 接收端 | 收到后 |
|---|---|
| 安卓手机 | EasyDrop 应用后台接收：文件存到「下载 / EasyDrop」，文字复制到剪贴板 |
| iPad | 邮件触发快捷指令：照片和视频进「照片」，其他文件进 `iCloud Drive/easydrop/`，文字复制到剪贴板 |
| Windows 电脑 | 存到桌面的 `EasyDrop` 文件夹（可改），弹出通知；文字和图片可直接 Ctrl+V |

任何设备也都可以用浏览器打开 `https://你的域名/drop/` 直接上传，或在「手机收件箱」里手动取件。

## 目录

1. [部署服务器](#1-部署服务器)
2. [安卓手机](#2-安卓手机)
3. [iPad](#3-ipad)
4. [Windows 电脑](#4-windows-电脑)
5. [配置项](#配置项) · [维护](#维护) · [安全](#安全) · [接口](#接口) · [开发](#开发)

## 1. 部署服务器

### 准备

1. 一台有 `root` 或 `sudo` 权限的 Ubuntu/Debian 服务器。
2. 一个域名，例如 `drop.example.com`，添加 **A 记录**指向服务器公网 IPv4。
3. 云服务器安全组放行 TCP **80** 和 **443**。
4. 一个能发信的邮箱的 SMTP 信息（服务器地址、端口、SSL/STARTTLS、账号、密码或授权码）。很多邮箱要用单独的“SMTP 授权码”，不能用登录密码。用来给 iPad 发“有新文件”的触发邮件。
5. iPad 上已登录「邮件」App 的 iCloud 邮箱，用来接收触发邮件。推荐使用 iCloud 邮箱。

### 一键部署

SSH 登录服务器后运行：

```bash
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/kk1355315/EasyDrop.git
cd EasyDrop
sudo bash deploy/setup.sh
```

脚本会逐项提问，带 `【必须】` 的必须填写：

| 问题 | 填写 | 示例 |
|---|---|---|
| 公网域名 | 只填域名，不写 `https://`，不加 `/drop` | `drop.example.com` |
| HTTPS 证书通知邮箱 | 接收证书过期提醒 | `admin@example.com` |
| SMTP 服务器 / 端口 / 加密方式 | 邮箱服务商提供；465 选 1（SSL），587 选 2（STARTTLS） | `smtp.example.com` / `465` / `1` |
| SMTP 登录账号、密码或授权码 | 密码输入时不显示 | `sender@example.com` |
| 发件人邮箱 | 通常直接回车 | |
| iPad 的 iCloud 邮箱 | 接收触发邮件 | `name@icloud.com` |
| 触发邮件主题、保留小时数 | 直接回车用默认值 `DROP_READY`、48 | |
| 网页登录密码 | 可自己设置；直接回车自动生成 | |

完成后会显示网页地址、登录密码、iPad 快捷指令的服务器地址和 `PULL_TOKEN`，保存到密码管理器里。

### 启用电脑功能

在同一目录运行：

```bash
sudo bash deploy/enable-pc.sh
```

它保留现有配置，只新增电脑令牌并更新服务（还会给 Nginx 加上 `/drop-pc/` 入口），最后显示三项，装 Windows 客户端时要用：服务地址、`PC_PULL_TOKEN`、`SENDER_KEY`。不用电脑的话可以跳过这一步。

已经有 Docker 和 Nginx 的，也可以手动部署，见[手动部署](#手动部署)。

## 2. 安卓手机

### 发送：安装两个分享入口

分享入口是两个 PWA，用 Chrome 安装：

1. 用 Chrome 打开 `https://drop.example.com/drop/`，输入登录密码。
2. 点页面上的「安装到手机分享菜单」，或 Chrome 菜单 →「安装应用」。系统分享菜单里会出现「发到 iPad」。
3. 再打开 `https://drop.example.com/drop-pc/`，同样安装一次，得到「发到电脑」。

两个入口必须使用互不包含的路径（`/drop/` 和 `/drop-pc/`），否则 Chrome 可能不显示第二个应用的安装按钮，参见 [Chrome 对同域名多个 PWA 的说明](https://web.dev/articles/building-multiple-pwas-on-the-same-domain)。仅“添加到主屏幕”的普通快捷方式不会出现在分享菜单里。

分享照片、文件、文字和链接都可以。文字和链接到了电脑和 iPad 会直接进剪贴板。

### 接收：安装 EasyDrop 应用

需要安卓 10 及以上。

1. 手机浏览器打开 `https://drop.example.com/drop/setup/`，下载安卓安装包并安装。
2. 打开应用，填写服务地址 `https://drop.example.com/drop` 和登录密码，点「开启自动接收」，允许通知。
3. 在系统设置里允许 EasyDrop 自启动、后台运行（vivo、小米、华为等系统默认会限制，不开会收不到）。

应用常驻一个“自动接收”通知，用长连接等待新文件。文件校验通过并保存后，服务器副本才会删除。应用内可以随时暂停。

> 安卓安装包不在仓库里，需要自己构建一次，见[构建安卓应用](#构建安卓应用)。没有构建时安装页会提示“安装包未发布”，此时手机仍可在网页的「手机收件箱」里手动下载。

## 3. iPad

iPad 需要做两件事：导入快捷指令，再建一个邮件自动化。快捷指令文件已经签名，可以直接导入，不含任何服务器地址或密钥，安装时按提示粘贴自己的配置。

### 接收文件

1. 在 iPad 上打开 [shortcut/接收文件新.shortcut](shortcut/接收文件新.shortcut) 并添加。添加时填写：
   - 服务器地址：`https://drop.example.com`（只写协议和域名，**不要**加 `/drop`）
   - 访问 Token：部署时显示的 `PULL_TOKEN`
2. 在 iPad 解锁状态下手动运行一次「接收文件新」，允许访问服务器、「照片」和 iCloud Drive。不先允许的话，以后锁屏自动运行会停在权限询问上。

### 发送和接收文字

1. 用 Safari 打开 `https://drop.example.com/drop/setup/`，登录。
2. 页面上每一行先点「复制…配置」，再下载并打开对应的快捷指令，添加时把配置粘贴进去。共三个：「发到手机」「发到电脑」「接收文字」。如果单独下载出现乱码，改用页面上的 ZIP 包，在「文件 → 下载项」里解压。
3. 手动运行一次「接收文字」，允许访问网络。

之后在任何 App 里选中文字、照片或文件 → 分享 →「发到手机」或「发到电脑」。若分享菜单里没有，在菜单底部点「编辑操作」添加。

### 邮件自动化（必须）

快捷指令文件不能自带“个人自动化”，每台 iPad 要手工建一次：

```text
快捷指令 → 自动化 → 右上角“+” → 电子邮件
  主题包含：DROP_READY（与部署时的触发邮件主题一致）
  账户：部署时填写的 iCloud 邮箱
  发件人、收件人：留空
  运行方式：立即运行
下一步 → 添加两个动作：
  运行快捷指令 → 接收文字
  运行快捷指令 → 接收文件新
```

确认没有开启“运行前询问”。完成后的流程是：

```text
服务器收到发给 iPad 的内容 → 发出主题为 DROP_READY 的邮件 → iPad 自动化立即运行
  → 接收文字：文字写入剪贴板
  → 接收文件新：照片/视频进「照片」，其他文件进 iCloud Drive/easydrop/
```

测试：锁屏 iPad，在安卓上分享一个文件到「发到 iPad」，等邮件到达后解锁检查「照片」或 `iCloud Drive/easydrop/`。之后日常不需要打开快捷指令 App。

## 4. Windows 电脑

一个程序 `EasyDrop.exe` 同时负责接收和发送。需要先在服务器上[启用电脑功能](#启用电脑功能)。

### 安装

电脑需要 Python 3.11+（安装时保留 Python Launcher `py`）、PowerShell 7 和 Git。发送端用 Windows 自带的 .NET Framework 现场编译，不需要额外安装。

```powershell
git clone https://github.com/kk1355315/EasyDrop.git "$env:USERPROFILE\EasyDrop"
Set-Location "$env:USERPROFILE\EasyDrop"
pwsh -NoProfile -ExecutionPolicy Bypass -File .\desktop\install.ps1 -ServerUrl https://drop.example.com/drop -Token <PC_PULL_TOKEN> -SenderKey <SENDER_KEY>
```

三个值来自 `enable-pc.sh` 的输出。不带参数运行会逐项询问；不填发送密钥则只装接收。其他参数：

| 参数 | 作用 |
|---|---|
| `-Destination D:\收件` | 改保存位置（默认桌面的 `EasyDrop` 文件夹） |
| `-NoAutostart` | 不写开机自启（由其他工具负责启动时） |
| `-Uninstall` | 卸载，保留已收到的文件 |

配置、日志和接收记录在 `%USERPROFILE%\.easydrop`，目录只有当前用户能读。

### 接收

电脑开机登录并联网即可接收，锁屏也可以。收到后弹出 Windows 通知（点击打开接收文件夹）。文字和图片会同时复制到剪贴板，可直接 Ctrl+V。同名文件自动加 `(1)`、`(2)`，不会覆盖。电脑离线时文件暂存服务器，上线后继续接收（受保留时间限制）。

### 发送

- **悬浮球**：贴在屏幕边上的小圆球。在任何应用里复制文字、图片或文件后，球会变蓝并标出内容类型（文 / 图 / 文件数），点一下选「发到手机」或「发到 iPad」。也可以把文件、图片、文字直接拖到球上。拖动可换位置，松手自动吸边。全屏游戏和视频时自动隐藏；密码管理器标记为敏感的复制内容不会点亮球。
- **资源管理器右键**：选中文件或文件夹 → 右键 →「发到手机」/「发到 iPad」。多选合并成一次发送，文件夹自动打包成 zip。Windows 11 默认菜单里在「显示更多选项」下。

### 查看和停止

右键悬浮球可以看到电脑接收状态、打开接收文件夹、隐藏悬浮球或退出。退出会同时停止接收；接收程序意外退出时，悬浮球会自动重新拉起它。

```powershell
Get-Content "$env:USERPROFILE\.easydrop\receiver.log" -Tail 30   # 接收日志
Get-Content "$env:USERPROFILE\.easydrop\easydrop.log" -Tail 30   # 悬浮球、发送日志
Remove-ItemProperty HKCU:\Software\Microsoft\Windows\CurrentVersion\Run -Name EasyDrop   # 取消开机自启
```

## 配置项

配置在服务器项目目录的 `.env`，模板见 [.env.example](.env.example)。

| 变量 | 说明 |
|---|---|
| `BASE_PATH` | 部署路径，默认 `/drop`。附带的 iPad 快捷指令固定请求 `/drop`，建议不改 |
| `PUBLIC_BASE_URL` | 外网完整地址，例如 `https://drop.example.com/drop` |
| `LOGIN_PASSWORD` | 网页登录密码，也用于安卓应用首次登录 |
| `SESSION_SECRET` | Cookie 签名密钥。各设备的发送密钥、手机接收密钥都由它派生，**轮换后所有设备需重新配置** |
| `PULL_TOKEN` | iPad 接收令牌 |
| `PC_PULL_TOKEN` | 电脑接收令牌，必须与 `PULL_TOKEN` 不同；留空则关闭电脑功能 |
| `MAX_FILE_BYTES` | 单个文件上限，默认 2 GiB |
| `RETENTION_HOURS` | 未接收文件保留小时数，默认 48 |
| `SMTP_HOST` `SMTP_PORT` `SMTP_SSL` `SMTP_USER` `SMTP_PASSWORD` `SMTP_FROM` | 发送触发邮件的 SMTP 设置 |
| `TRIGGER_TO` | 接收触发邮件的地址（iPad 的 iCloud 邮箱） |
| `TRIGGER_SUBJECT` | 触发邮件主题，默认 `DROP_READY`，须与 iPad 自动化一致 |

## 维护

在服务器的项目目录中：

```bash
sudo docker compose ps                         # 状态
sudo docker compose logs -f                    # 日志
git pull && sudo docker compose up -d --build  # 更新
sudo docker compose restart                    # 重启
```

运行数据在宿主机的 `data/`：`drop.sqlite3` 是队列，`files/` 是待接收文件。备份时停止容器，复制整个 `data/` 即可。

### 手动部署

已有 Docker 和 Nginx 时：复制 [.env.example](.env.example) 为 `.env`，填写所有标有 `【必须修改】` 的项（启用电脑功能再填 `PC_PULL_TOKEN`），按 [Nginx 示例](deploy/nginx-location.conf.example) 添加反向代理，然后：

```bash
mkdir -p data
docker compose build
docker compose run --rm --user root drop sh -c 'mkdir -p /data/files && chown -R app:app /data'
docker compose up -d
```

## 安全

- 只通过 HTTPS 对外提供服务；容器端口默认只绑定 `127.0.0.1:8012`。
- 每种设备、每个方向用独立的凭据：iPad 和电脑的接收令牌互不通用；电脑和 iPad 的发送密钥只能上传，不能读取或下载任何文件；手机接收密钥只能取发给手机的文件。
- 文件经 SHA-256 校验、接收端确认后立即删除服务器副本。
- 不要提交 `.env`、邮箱授权码、真实令牌、TLS 私钥或安卓签名证书。`/drop/setup/` 页面上的配置是个人凭据，不要转发。

安全问题请参阅 [SECURITY.md](SECURITY.md)。

## 接口

| 接口 | 鉴权 | 用途 |
|---|---|---|
| `POST /drop/upload`、`/drop/share`、`/drop-pc/share` | 登录 Cookie | 网页上传、安卓分享入口 |
| `POST /drop/send/{pc\|ipad}/{目标}` | `X-EasyDrop-Key` 发送密钥 | 电脑、iPad 原生发送；`files` 字段传文件，`text` 字段传文字 |
| `GET /drop/api/pending` · `GET /drop/api/file/{id}` · `POST /drop/api/ack/{id}` | `Bearer PULL_TOKEN` | iPad 取件、下载、确认删除 |
| `/drop/api/pc/…`（同上三个） | `Bearer PC_PULL_TOKEN` | 电脑取件 |
| `/drop/api/phone/…`（同上三个，`pending?wait=true` 长轮询） | 手机接收密钥 | 安卓应用取件 |
| `GET /drop/ipad-text` · `POST /drop/ipad-text/{id}` | `X-EasyDrop-Key` | iPad「接收文字」 |

## 开发

```bash
python -m venv .venv
. .venv/bin/activate          # Windows：.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest
```

| 目录 | 内容 |
|---|---|
| `app/` | 服务端（FastAPI）和网页；`app/packages/` 放安装页提供下载的快捷指令和安卓安装包 |
| `desktop/` | Windows 客户端：`EasyDrop.cs`（悬浮球、发送，并看管接收）、`receiver.py`（接收）、`install.ps1` |
| `android/` | 安卓接收应用源码，不依赖 Gradle |
| `shortcut/` | iPad 快捷指令：已签名的「接收文件新」，以及生成发送 / 接收文字模板的 `build_share.py` |
| `deploy/` | 一键部署、启用电脑功能、Nginx 示例 |

### 构建安卓应用

需要 JDK 17+ 和 Android SDK（build-tools 和任一 platform），可用 `JAVA_HOME`、`ANDROID_HOME` 指定路径。在 Windows 上运行：

```powershell
pwsh android/build.ps1
```

生成的 `.local/packages/EasyDrop.apk` 复制到服务器的 `app/packages/`，安装页即可下载。应用不含服务地址，首次打开时由用户填写，所以同一个安装包适用于任何自建实例。第一次构建会在 `%USERPROFILE%\.easydrop` 生成签名证书，请单独备份：换了证书，手机上就无法覆盖安装旧版本。

### 重新生成 iPad 快捷指令

`python shortcut/build_share.py` 生成三个不含个人配置的模板到 `.local/`。快捷指令必须经 Apple 签名才能导入，在 Mac 上用 `shortcuts sign --mode anyone` 签名后放回 `app/packages/`。

## License

[MIT](LICENSE)
