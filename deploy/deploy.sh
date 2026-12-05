#!/usr/bin/env bash
# Deploy Hydrolitics to a fresh Ubuntu/Debian server (idempotent; safe to re-run).
#
#   HOST=root@<server-ip> PACK=../uzspace_ch1_sardoba_flood_pack ./deploy/deploy.sh
#
# Requires SSH key login for $HOST. Copies the app and the data pack, installs
# Python via uv, runs the pipeline once, and starts systemd + nginx on port 80.
set -euo pipefail

HOST="${HOST:?set HOST=user@server}"
PACK="${PACK:-../uzspace_ch1_sardoba_flood_pack}"
SSH_OPTS="${SSH_OPTS:-}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ssh_() { ssh $SSH_OPTS "$HOST" "$@"; }

[ -d "$PACK/02_sar" ] || { echo "data pack not found at $PACK" >&2; exit 1; }

echo "==> system packages"
ssh_ 'export DEBIAN_FRONTEND=noninteractive
      command -v nginx >/dev/null && command -v rsync >/dev/null || { apt-get update -qq && apt-get install -y -qq nginx rsync curl ca-certificates; }
      id hydrolitics >/dev/null 2>&1 || useradd --system --home /opt/hydrolitics --shell /usr/sbin/nologin hydrolitics
      mkdir -p /opt/hydrolitics/app /opt/hydrolitics/data
      command -v /usr/local/bin/uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin sh'

echo "==> code"
rsync -az --delete -e "ssh $SSH_OPTS" \
  --exclude .git --exclude .venv --exclude cache --exclude __pycache__ --exclude '.env*' \
  "$ROOT/" "$HOST:/opt/hydrolitics/app/"

echo "==> data pack (not public; server-side only)"
rsync -az -e "ssh $SSH_OPTS" "${PACK%/}/" "$HOST:/opt/hydrolitics/data/uzspace_ch1_sardoba_flood_pack/"

echo "==> python env + pipeline"
ssh_ 'set -e; cd /opt/hydrolitics/app
      export UV_PYTHON_INSTALL_DIR=/opt/hydrolitics/python
      /usr/local/bin/uv venv --quiet --allow-existing --python 3.14 .venv
      /usr/local/bin/uv pip install --quiet --python .venv/bin/python -r requirements.txt
      mkdir -p cache
      [ -f outputs/web/meta.json ] || .venv/bin/python run_pack.py --pack /opt/hydrolitics/data/uzspace_ch1_sardoba_flood_pack --out outputs --web
      chown -R hydrolitics:hydrolitics /opt/hydrolitics'

echo "==> services"
ssh_ 'set -e
      others=$(ls /etc/nginx/sites-enabled | grep -vx -e default -e hydrolitics || true)
      if [ -n "$others" ]; then echo "other nginx sites found ($others) — not touching them; merge deploy/nginx.conf manually" >&2; exit 1; fi
      cp /opt/hydrolitics/app/deploy/hydrolitics.service /etc/systemd/system/hydrolitics.service
      cp /opt/hydrolitics/app/deploy/nginx.conf /etc/nginx/sites-available/hydrolitics
      ln -sf /etc/nginx/sites-available/hydrolitics /etc/nginx/sites-enabled/hydrolitics
      rm -f /etc/nginx/sites-enabled/default
      nginx -t
      systemctl daemon-reload
      systemctl enable --now hydrolitics
      systemctl restart hydrolitics
      systemctl reload nginx
      if command -v ufw >/dev/null && ufw status | grep -q active; then ufw allow 80/tcp; fi'

echo "==> health"
for i in $(seq 1 60); do
  if ssh_ 'curl -fs http://127.0.0.1/api/health' 2>/dev/null; then echo; echo "deployed: http://${HOST#*@}/"; exit 0; fi
  sleep 2
done
echo "health check failed — see: ssh $HOST journalctl -u hydrolitics -n 50" >&2; exit 1
