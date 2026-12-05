#!/usr/bin/env bash
# Hardened Meridian Ops Console bootstrap for Amazon Linux 2023 (ARM64 t4g.small).
#
# Runs on the EC2 instance (via UserData or SSM). Unlike ec2_bootstrap.sh:
#   - Installs the Docker Compose v2 CLI plugin (missing from AL2023's docker pkg)
#   - Installs uv to /usr/local/bin so non-interactive/root shells find it
#   - Runs npm install BEFORE mint-key.mjs (which resolves `pg` from platform/web)
#   - Binds Next.js strictly to 127.0.0.1:3101
#   - Puts nginx on :3100 enforcing CloudFront's secret X-Origin-Verify header
set -euo pipefail

S3_BUCKET="${1:?usage: ec2_hardened_bootstrap.sh <s3-bucket> <s3-key> <origin-verify-secret>}"
S3_KEY="${2:?missing s3-key}"
ORIGIN_VERIFY_SECRET="${3:?missing origin-verify-secret}"
APP_DIR="/opt/meridian"

log() { echo -e "\n==> [$(date -u +%H:%M:%S)] $*"; }

log "configuring 1G swapfile (protects Next.js build on 2 GiB RAM)"
if [[ ! -f /swapfile ]]; then
  fallocate -l 1G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  echo '/swapfile swap swap defaults 0 0' >> /etc/fstab
fi

log "installing system packages (docker, nginx, python3.12, git, jq)"
dnf install -y docker nginx python3.12 git tar gzip jq >/dev/null

if ! command -v node >/dev/null 2>&1; then
  log "installing Node.js 20"
  curl -fsSL https://rpm.nodesource.com/setup_20.x | bash - >/dev/null 2>&1
  dnf install -y nodejs >/dev/null
fi

log "installing Docker Compose v2 CLI plugin + uv"
ARCH="$(uname -m)"
mkdir -p /usr/local/lib/docker/cli-plugins /usr/libexec/docker/cli-plugins
if [[ ! -x /usr/local/lib/docker/cli-plugins/docker-compose ]]; then
  curl -fsSL "https://github.com/docker/compose/releases/download/v2.32.4/docker-compose-linux-${ARCH}" \
    -o /usr/local/lib/docker/cli-plugins/docker-compose
  chmod +x /usr/local/lib/docker/cli-plugins/docker-compose
fi
ln -sf /usr/local/lib/docker/cli-plugins/docker-compose /usr/libexec/docker/cli-plugins/docker-compose
docker compose version

if [[ ! -x /usr/local/bin/uv ]]; then
  curl -fsSL https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin sh >/dev/null 2>&1
fi
/usr/local/bin/uv --version

log "starting Docker"
systemctl enable --now docker
usermod -aG docker ec2-user || true

log "fetching clean codebase bundle from s3://${S3_BUCKET}/${S3_KEY}"
rm -rf "$APP_DIR"
mkdir -p "$APP_DIR"
aws s3 cp "s3://${S3_BUCKET}/${S3_KEY}" /tmp/meridian-codebase.tar.gz --only-show-errors
tar -xzf /tmp/meridian-codebase.tar.gz -C "$APP_DIR"
rm -f /tmp/meridian-codebase.tar.gz
chown -R ec2-user:ec2-user "$APP_DIR"

log "starting local Postgres container + loading deterministic demo seed"
cd "$APP_DIR/platform/db"
docker compose up -d
until docker compose exec -T meridian-db pg_isready -U meridian >/dev/null 2>&1; do sleep 2; done
UV_PYTHON=python3.12 PATH="/usr/local/bin:$PATH" ./load.sh demo
docker compose exec -T meridian-db psql -U meridian -d meridian -q -v ON_ERROR_STOP=1 < api.sql

log "installing web dependencies + building Next.js Ops Console"
su - ec2-user -c "cd '$APP_DIR/platform/web' && npm install --no-audit --no-fund --silent"
printf 'MERIDIAN_DB_URL=postgresql://meridian:meridian@localhost:5432/meridian\n' > "$APP_DIR/platform/web/.env.local"
chown ec2-user:ec2-user "$APP_DIR/platform/web/.env.local"
su - ec2-user -c "cd '$APP_DIR/platform/web' && npm run build"

log "minting scoped type_a and type_b analyst keys"
cd "$APP_DIR/platform/db"
MERIDIAN_DB_URL="postgresql://meridian:meridian@localhost:5432/meridian" \
  node mint-key.mjs --demo > "$APP_DIR/ANALYST_KEYS.txt"
chmod 600 "$APP_DIR/ANALYST_KEYS.txt"

log "configuring meridian.service on 127.0.0.1:3101"
cat > /etc/systemd/system/meridian.service <<UNIT
[Unit]
Description=Meridian Ops Console (loopback behind nginx)
After=docker.service
Requires=docker.service

[Service]
Type=simple
WorkingDirectory=$APP_DIR/platform/web
Environment=NODE_ENV=production
Environment=HOSTNAME=127.0.0.1
Environment=PORT=3101
Environment=MERIDIAN_DB_URL=postgresql://meridian:meridian@localhost:5432/meridian
ExecStart=/usr/bin/npx next start -H 127.0.0.1 -p 3101
Restart=always
User=ec2-user

[Install]
WantedBy=multi-user.target
UNIT

log "configuring nginx origin-verify proxy on :3100"
cat > /etc/nginx/conf.d/meridian.conf <<NGINX
server {
    listen 3100 default_server;
    server_name _;
    server_tokens off;

    if (\$http_x_origin_verify != "${ORIGIN_VERIFY_SECRET}") {
        return 403;
    }

    location / {
        proxy_pass http://127.0.0.1:3101;
        proxy_http_version 1.1;
        proxy_set_header Host \$http_host;
        proxy_set_header X-Forwarded-Host \$http_host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_read_timeout 60s;
    }
}
NGINX
chmod 640 /etc/nginx/conf.d/meridian.conf
chown root:nginx /etc/nginx/conf.d/meridian.conf

systemctl daemon-reload
systemctl enable --now meridian
nginx -t
systemctl enable --now nginx
systemctl restart nginx

log "waiting for loopback health check"
for _ in $(seq 1 30); do
  if curl -fsS -H "X-Origin-Verify: ${ORIGIN_VERIFY_SECRET}" http://127.0.0.1:3100/api/v1/health >/dev/null 2>&1; then
    break
  fi
  sleep 2
done
curl -fsS -H "X-Origin-Verify: ${ORIGIN_VERIFY_SECRET}" http://127.0.0.1:3100/api/v1/health
echo
touch /var/run/meridian-bootstrap.done
log "Meridian bootstrap complete."
