#!/usr/bin/env bash
# 更新已部署的 EasyDrop：拉取最新代码、下载最新安卓应用、重建并重启服务。配置和数据不变。
# 用法：在项目目录运行 sudo bash deploy/update.sh
set -Eeuo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
if [[ ! -f .env ]]; then
  echo '当前目录没有 .env，请先用 deploy/setup.sh 部署。' >&2
  exit 1
fi
echo "[1/3] 拉取最新代码……"
git pull --ff-only
echo "[2/3] 下载最新安卓应用……"
if curl -fsSL --retry 2 -o app/packages/EasyDrop.apk.new \
  "https://github.com/kk1355315/EasyDrop/releases/latest/download/EasyDrop.apk"; then
  mv app/packages/EasyDrop.apk.new app/packages/EasyDrop.apk
else
  rm -f app/packages/EasyDrop.apk.new
  echo "提示：安卓安装包下载失败，继续使用现有版本。"
fi
echo "[3/3] 重建并重启……"
docker compose up -d --build
for _ in {1..30}; do
  if docker compose exec -T drop python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)" >/dev/null 2>&1; then
    echo "更新完成：$(git log --oneline -1)"
    exit 0
  fi
  sleep 2
done
echo "服务没有在一分钟内就绪，请查看：sudo docker compose logs --tail 50" >&2
exit 1
