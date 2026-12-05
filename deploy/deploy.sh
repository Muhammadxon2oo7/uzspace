#!/usr/bin/env bash
# Deploy Hydrolitics to an Ubuntu/Debian server (idempotent; safe to re-run).
#
#   HOST=root@<server> DOMAIN=api.example.org PACK=../uzspace_ch1_sardoba_flood_pack ./deploy/deploy.sh
#
# Requires SSH key login for $HOST and a DNS A record DOMAIN -> server.
# Copies the app and the data pack, installs Python via uv, runs the pipeline
# once, starts a hardened systemd service on 127.0.0.1:$PORT and publishes it
# through an nginx name-based virtual host with a Let's Encrypt certificate.
# Other nginx sites on the host are left untouched.
set -euo pipefail

HOST="${HOST:?set HOST=user@server}"
DOMAIN="${DOMAIN:?set DOMAIN=api.example.org}"
PORT="${PORT:-8710}"
PACK="${PACK:-../uzspace_ch1_sardoba_flood_pack}"
SSH_OPTS="${SSH_OPTS:-}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ssh_() { ssh $SSH_OPTS "$HOST" "$@"; }

[ -d "$PACK/02_sar" ] || { echo "data pack not found at $PACK" >&2; exit 1; }
[[ "$DOMAIN" =~ ^[A-Za-z0-9.-]+$ ]] || { echo "bad DOMAIN" >&2; exit 1; }
[[ "$PORT" =~ ^[0-9]+$ ]] || { echo "bad PORT" >&2; exit 1; }

echo "==> preflight"
ssh_ "set -e
      if ss -ltnp | grep -q ':$PORT ' && ! ss -ltnp | grep ':$PORT ' | grep -q python; then
        echo 'port $PORT is used by another program — re-run with PORT=<free port>' >&2; exit 1; fi
      if [ -e /etc/nginx/sites-enabled ] && grep -rlsw 'server_name $DOMAIN' /etc/nginx/sites-enabled | grep -v hydrolitics; then
        echo '$DOMAIN is already configured in another nginx site — not touching it' >&2; exit 1; fi"

echo "==> system packages"
ssh_ 'export DEBIAN_FRONTEND=noninteractive
      need=""
      for p in nginx rsync curl certbot; do command -v $p >/dev/null || need=1; done
      dpkg -s python3-certbot-nginx >/dev/null 2>&1 || need=1
      [ -z "$need" ] || { apt-get update -qq && apt-get install -y -qq nginx rsync curl ca-certificates certbot python3-certbot-nginx; }
      id hydrolitics >/dev/null 2>&1 || useradd --system --home /opt/hydrolitics --shell /usr/sbin/nologin hydrolitics
      mkdir -p /opt/hydrolitics/app /opt/hydrolitics/data
      [ -x /usr/local/bin/uv ] || curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh'

echo "==> code"
rsync -az --delete -e "ssh $SSH_OPTS" \
  --exclude .git --exclude .venv --exclude cache --exclude __pycache__ --exclude '.env*' \
  "$ROOT/" "$HOST:/opt/hydrolitics/app/"

echo "==> data pack (server-side only, never published)"
rsync -az -e "ssh $SSH_OPTS" "${PACK%/}/" "$HOST:/opt/hydrolitics/data/uzspace_ch1_sardoba_flood_pack/"

echo "==> python env + pipeline"
ssh_ 'set -e; cd /opt/hydrolitics/app
      export UV_PYTHON_INSTALL_DIR=/opt/hydrolitics/python
      /usr/local/bin/uv venv --quiet --allow-existing --python 3.14 .venv
      /usr/local/bin/uv pip install --quiet --python .venv/bin/python -r requirements.txt
      mkdir -p cache
      [ -f outputs/web/meta.json ] || .venv/bin/python run_pack.py --pack /opt/hydrolitics/data/uzspace_ch1_sardoba_flood_pack --out outputs --web
      chown -R hydrolitics:hydrolitics /opt/hydrolitics'

echo "==> service + nginx vhost"
ssh_ "set -e
      sed 's/__PORT__/$PORT/g' /opt/hydrolitics/app/deploy/hydrolitics.service > /etc/systemd/system/hydrolitics.service
      if [ ! -f /etc/letsencrypt/live/$DOMAIN/fullchain.pem ]; then
        sed -e 's/__PORT__/$PORT/g' -e 's/__DOMAIN__/$DOMAIN/g' /opt/hydrolitics/app/deploy/nginx.conf > /etc/nginx/sites-available/hydrolitics
      fi
      ln -sf /etc/nginx/sites-available/hydrolitics /etc/nginx/sites-enabled/hydrolitics
      nginx -t
      systemctl daemon-reload
      systemctl enable --quiet hydrolitics
      systemctl restart hydrolitics
      systemctl reload nginx
      if command -v ufw >/dev/null && ufw status | grep -q 'Status: active'; then ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null; fi"

echo "==> HTTPS certificate"
ssh_ "set -e
      [ -f /etc/letsencrypt/live/$DOMAIN/fullchain.pem ] || \
        certbot --nginx -d $DOMAIN --non-interactive --agree-tos --register-unsafely-without-email --redirect
      nginx -t && systemctl reload nginx"

echo "==> health"
for i in $(seq 1 90); do
  if curl -fsS -m 5 "https://$DOMAIN/api/health"; then echo; echo "deployed: https://$DOMAIN/"; exit 0; fi
  sleep 2
done
echo "health check failed — see: ssh $HOST journalctl -u hydrolitics -n 50" >&2; exit 1
