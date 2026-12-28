#!/usr/bin/env bash
# Usage (as root on a fresh Ubuntu 24.04): ./setup.sh browser.example.com
# Safe to run again: it keeps the existing secret.
set -euo pipefail
domain="${1:?usage: setup.sh <domain pointing at this server>}"
cd "$(dirname "$0")"

if ! command -v docker >/dev/null; then
  curl -fsSL https://get.docker.com | sh
fi

apt-get install -y ufw
ufw allow 22/tcp
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable

if [ ! -f .env ]; then
  printf 'DOMAIN=%s\nBROWSER_SECRET=%s\n' "$domain" "$(openssl rand -hex 24)" > .env
  chmod 600 .env
fi
sed -i "s/^DOMAIN=.*/DOMAIN=$domain/" .env

docker compose up -d
docker compose ps

secret="$(sed -n 's/^BROWSER_SECRET=//p' .env)"
echo
echo "Add to rasd.env:"
echo "SCRAPER_BROWSER_ENDPOINT=wss://$domain/$secret"
