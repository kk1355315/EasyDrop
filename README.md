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

1. 一台有 `root` 或 `sudo` 权限的 Ubuntu/Debian 服务器，云服务器安全组放行 TCP **80** 和 **443**。
2. 一个域名，例如 `drop.example.com`，添加 **A 记录**指向服务器公网 IPv4。
3. （用 iPad 才需要）一个能发信的邮箱的 SMTP 信息，以及 iPad 上已登录「邮件」App 的 iCloud 邮箱。服务器靠给 iPad 发邮件来唤醒快捷指令。很多邮箱要用单独的“SMTP 授权码”，不能用登录密码。

### 一键部署

SSH 登录服务器后运行：

```bash
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/kk1355315/EasyDrop.git
cd EasyDrop
sudo bash deploy/setup.sh
```

脚本会问：域名、HTTPS 证书通知邮箱、是否配置 iPad 发信邮箱（不用 iPad 输入 `n` 跳过），然后自动安装 Docker、Nginx、HTTPS 证书和 EasyDrop，生成所有令牌，并下载安卓接收应用。最后只显示两样东西：

```text
https://drop.example.com/drop/setup/
登录密码：……
```

**之后每台设备只需打开这个网址、登录，按页面上对应设备的一节点几下按钮。** 令牌和密钥都由设置页一键复制或直接带入，不用抄写。

> 2026 年 12 月之前部署的老服务器：先 `git pull` 拿到更新脚本，运行 `sudo bash deploy/update.sh`，然后运行 `sudo bash deploy/enable-pc.sh` 生成电脑令牌，设置页就有完整功能。

## 2. 安卓手机

用 Chrome 打开设置页，选「安卓手机」：

1. **安装 EasyDrop 应用**（安卓 10 及以上）：点「下载安装包」安装。
2. **一键配置**：点「一键配置」，应用自动打开并连上服务器，不用输入。
3. **允许后台运行**：在系统设置里允许 EasyDrop 的通知、自启动和后台运行（vivo、小米、华为等系统默认会限制，不开会收不到）。应用里有直达按钮。

一个应用同时负责收和发：

- **发送**：在任意应用里点「分享」，选「发到电脑」或「发到 iPad」。上传在后台进行，通知栏显示进度和结果。建议在分享菜单的「编辑」里把这两项置顶。
- **接收**：常驻一个“自动接收”通知，用长连接等待新文件。文件存到「下载 / EasyDrop」，文字直接复制到剪贴板。文件校验并保存后，服务器副本才会删除。应用内可以随时暂停。

不想装应用的话，设置页里也提供网页版分享入口（Chrome 的“安装到手机分享菜单”），只能发送、不能自动接收。

安卓 1.5、Windows 新版和网页选文件上传时，超过 4 MiB 的一批文件会自动拆成 4 MiB 的分块，最多同时发送 4 块。网络出错时每块最多重试 3 次。所有分块到齐后，接收端才会看到文件。应用退出后需重新发送。浏览器的系统分享入口仍使用原生表单上传。

## 3. iPad

已安装旧版的用户只需替换「发到手机」「发到电脑」两条快捷指令。原有接收和邮件自动化保持不变。分享时逐个传文件，单个文件超过 64 MB 时，快捷指令先把整个文件编码为 Base64 文本，再按顺序分块上传。服务端在交付前核对 SHA-256。超大文件可能受 iPad 可用内存限制。

用 Safari 打开设置页的「iPad」一节：

1. **接收文件**：下载「接收文件新」，添加时会问服务器地址和访问令牌，各点一次「复制」再粘贴。
2. **发送和接收文字**：「发到手机」「发到电脑」「接收文字」三个快捷指令，同样先点「复制配置」再添加、粘贴。单独下载文件名乱码时，用页面上的 ZIP 一次下载全部。
3. 在快捷指令 App 里把「接收文件新」「接收文字」各手动运行一次，允许访问网络、「照片」和 iCloud Drive。
4. **邮件自动化**：苹果不允许网页或文件代建自动化，需要手动建一次，设置页上有逐步说明：

```text
快捷指令 → 自动化 → 右上角“+” → 电子邮件
  主题包含：DROP_READY　账户：部署时填写的 iCloud 邮箱　运行方式：立即运行
下一步 → 运行快捷指令「接收文字」→ 运行快捷指令「接收文件新」
```

之后在任何 App 里选中内容 → 分享 →「发到手机」或「发到电脑」（菜单里没有的话，在底部「编辑操作」里添加）。发给 iPad 的内容会自动接收：照片和视频进「照片」，其他文件进 `iCloud Drive/easydrop/`，文字进剪贴板。

## 4. Windows 电脑

在设置页的「Windows 电脑」一节点「复制安装命令」，然后在电脑上右键「开始」→「终端」或「Windows PowerShell」，粘贴回车。不需要管理员，也不需要 Git；电脑上没有 Python 3.11+ 时，会自动下载一个只给 EasyDrop 用的便携版，不改系统环境。

装好后一个程序 `EasyDrop.exe` 同时负责收和发，登录 Windows 后自动运行：

- **接收**：发给电脑的文件存到桌面的 `EasyDrop` 文件夹并弹出通知（点击打开文件夹）；文字和图片同时复制到剪贴板，可直接 Ctrl+V。同名文件自动加 `(1)`、`(2)`。电脑离线时文件暂存服务器，上线后继续接收。
- **悬浮球**：贴在屏幕边上的小圆球。在任何应用里复制文字、图片或文件后，球会变蓝并标出内容类型，点一下选「发到手机」或「发到 iPad」；也可以把内容直接拖到球上。拖动可换位置，松手自动吸边；全屏游戏和视频时自动隐藏；密码管理器标记为敏感的复制内容不会点亮球。
- **资源管理器右键**：选中文件或文件夹 → 右键 →「发到手机」/「发到 iPad」。多选合并发送，文件夹自动打包成 zip。Windows 11 默认菜单里在「显示更多选项」下。

右键悬浮球可以看电脑接收状态、打开接收文件夹、隐藏或退出（退出会同时停止接收；接收程序意外退出时悬浮球会自动拉起它）。配置和日志在 `%USERPROFILE%\.easydrop`，只有当前用户能读。

在仓库里也可以直接运行安装脚本，参数：`-ServerUrl`、`-Token`（`PC_PULL_TOKEN`）、`-SenderKey`（`enable-pc.sh` 会显示），以及 `-Destination D:\收件` 改保存位置、`-NoAutostart` 不写开机自启、`-PortablePython` 强制用便携版 Python、`-Uninstall` 卸载（保留已收到的文件）。

## 配置项

配置在服务器项目目录的 `.env`，模板见 [.env.example](.env.example)。

| 变量 | 说明 |
|---|---|
| `BASE_PATH` | 部署路径，默认 `/drop`。附带的 iPad 快捷指令固定请求 `/drop`，建议不改 |
| `PUBLIC_BASE_URL` | 外网完整地址，例如 `https://drop.example.com/drop` |
| `LOGIN_PASSWORD` | 网页登录密码，也用于安卓应用首次登录 |
| `SESSION_SECRET` | Cookie 签名密钥。各设备的发送密钥、手机接收密钥都由它派生，**轮换后所有设备需重新配置** |
| `PULL_TOKEN` | iPad 接收令牌 |
| `PC_PULL_TOKEN` | 电脑接收令牌，必须与 `PULL_TOKEN` 不同；部署脚本自动生成，留空则关闭电脑功能 |
| `MAX_FILE_BYTES` | 单个文件上限，默认 2 GiB |
| `RETENTION_HOURS` | 未接收文件保留小时数，默认 48 |
| `SMTP_HOST` `SMTP_PORT` `SMTP_SSL` `SMTP_USER` `SMTP_PASSWORD` `SMTP_FROM` | 发送 iPad 触发邮件的 SMTP 设置；不用 iPad 可留空 |
| `TRIGGER_TO` | 接收触发邮件的地址（iPad 的 iCloud 邮箱） |
| `TRIGGER_SUBJECT` | 触发邮件主题，默认 `DROP_READY`，须与 iPad 自动化一致 |

## 维护

在服务器的项目目录中：

```bash
sudo docker compose ps                         # 状态
sudo docker compose logs -f                    # 日志
sudo bash deploy/update.sh                     # 更新（代码、安卓应用一起更新，配置和数据不变）
sudo docker compose restart                    # 重启
```

运行数据在宿主机的 `data/`：`drop.sqlite3` 是队列，`files/` 是待接收文件。备份时停止容器，复制整个 `data/` 即可。

### 手动部署

已有 Docker 和 Nginx 时：复制 [.env.example](.env.example) 为 `.env`，填写所有标有 `【必须修改】` 的项（含 `PC_PULL_TOKEN`），按 [Nginx 示例](deploy/nginx-location.conf.example) 添加反向代理，然后：

```bash
docker compose build
mkdir -p data/files
sudo chown -R "$(docker compose run --rm --no-deps -T drop id -u):$(docker compose run --rm --no-deps -T drop id -g)" data
docker compose up -d
```

## 安全

- 只通过 HTTPS 对外提供服务；容器端口默认只绑定 `127.0.0.1:8012`。
- 每种设备、每个方向用独立的凭据：iPad 和电脑的接收令牌互不通用；电脑和 iPad 的发送密钥只能上传，不能读取或下载任何文件；手机接收密钥只能取发给手机的文件。
- 文件经 SHA-256 校验、接收端确认后立即删除服务器副本。
- 不要提交 `.env`、邮箱授权码、真实令牌、TLS 私钥或安卓签名证书。
- 设置页 `/drop/setup/` 在登录后提供各设备的令牌和安装命令，所以**登录密码等同于全部设备的钥匙**，请用足够长的随机密码，不要转发设置页上的内容。

安全问题请参阅 [SECURITY.md](SECURITY.md)。

## 接口

| 接口 | 鉴权 | 用途 |
|---|---|---|
| `POST /drop/upload`、`/drop/share`、`/drop-pc/share` | 登录 Cookie | 网页上传、安卓分享入口 |
| `GET /drop/setup/device/{android\|ipad\|windows}` | 登录 Cookie | 设置页的一键配置（安卓配置链接、iPad 接收令牌、Windows 安装命令） |
| `GET /drop/setup/client/{文件}` | 公开 | Windows 客户端源码，供一键安装命令下载，不含任何配置 |
| `POST /drop/send/{pc\|ipad\|phone}/{目标}` | `X-EasyDrop-Key` 发送密钥 | 电脑、iPad、安卓应用发送；`files` 字段传文件，`text` 字段传文字 |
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
| `android/` | 安卓应用源码（接收 + 分享菜单发送），不依赖 Gradle |
| `shortcut/` | iPad 快捷指令：已签名的「接收文件新」，以及生成发送 / 接收文字模板的 `build_share.py` |
| `deploy/` | 一键部署、启用电脑功能、Nginx 示例 |

### 构建安卓应用

需要 JDK 17+ 和 Android SDK（build-tools 和任一 platform），可用 `JAVA_HOME`、`ANDROID_HOME` 指定路径。在 Windows 上运行：

```powershell
pwsh android/build.ps1
```

生成的 `.local/packages/EasyDrop.apk` 发布到 GitHub Release（部署脚本从 `releases/latest` 自动下载），或直接复制到服务器的 `app/packages/` 后重新构建镜像。应用不含服务地址，首次打开时由用户填写，所以同一个安装包适用于任何自建实例。第一次构建会在 `%USERPROFILE%\.easydrop` 生成签名证书，请单独备份：换了证书，手机上就无法覆盖安装旧版本。

### 重新生成 iPad 快捷指令

`python shortcut/build_share.py` 生成三个不含个人配置的模板到 `.local/`。快捷指令必须经 Apple 签名才能导入，在 Mac 上用 `shortcuts sign --mode anyone` 签名后放回 `app/packages/`。

## License

[MIT](LICENSE)
