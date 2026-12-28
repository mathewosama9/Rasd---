#!/usr/bin/env bash
# Runs every minute: restarts what is unhealthy, keeps the disk free, and tells Telegram about what it could not fix
# (ALERT_TELEGRAM_CHAT_ID in .env; without it, only /var/log/rasd-watchdog.log).
set -uo pipefail
cd /opt/rasd || exit 1
state=/var/lib/rasd-watchdog
mkdir -p "$state"
exec 9> "$state/lock"
flock -n 9 || exit 0

setting() { sed -n "s/^$1=//p" .env | tail -1; }
log() { echo "$(date -Is) $*" >> /var/log/rasd-watchdog.log; }
alert() { # key message: at most once an hour per key
  log "$2"
  local mark="$state/alert-$1" chat token
  [ -f "$mark" ] && [ "$(($(date +%s) - $(stat -c %Y "$mark")))" -lt 3600 ] && return
  touch "$mark"
  chat="$(setting ALERT_TELEGRAM_CHAT_ID)"
  token="$(setting TELEGRAM_BOT_TOKEN)"
  [ -n "$chat" ] && [ -n "$token" ] && curl -s -m 10 -o /dev/null "https://api.telegram.org/bot$token/sendMessage" \
    --data-urlencode "chat_id=$chat" --data-urlencode "text=رصد: $2"
}

for id in $(docker ps -q --filter label=com.docker.compose.project=rasd --filter health=unhealthy); do
  name="$(docker inspect --format '{{.Name}}' "$id")"
  docker restart "$id" > /dev/null
  alert "unhealthy${name#/}" "$name was unhealthy and was restarted"
done

site="$(setting SITE_ADDRESS)"
if [ "${site#:}" != "$site" ]; then
  code="$(curl -s -o /dev/null -m 10 -w '%{http_code}' http://127.0.0.1/api/v1/health)"
else
  code="$(curl -s -o /dev/null -m 10 -w '%{http_code}' --resolve "$site:443:127.0.0.1" "https://$site/api/v1/health")"
fi
fails="$(cat "$state/fails" 2> /dev/null || echo 0)"
if [ "$code" = 200 ]; then
  [ "$fails" -ge 3 ] && alert recovered "the site is back"
  echo 0 > "$state/fails"
else
  fails=$((fails + 1))
  echo "$fails" > "$state/fails"
  if [ "$fails" -eq 3 ] || [ "$((fails % 15))" -eq 0 ]; then
    docker compose up -d >> /var/log/rasd-watchdog.log 2>&1
    alert down "the site is not answering (HTTP $code); services were started again"
  fi
fi

disk="$(df --output=pcent / | tail -1 | tr -dc 0-9)"
if [ "$disk" -ge 85 ]; then
  docker image prune -f > /dev/null
  docker builder prune -f > /dev/null
  disk="$(df --output=pcent / | tail -1 | tr -dc 0-9)"
  [ "$disk" -ge 85 ] && alert disk "disk is $disk% full"
fi

avail="$(free -m | awk 'NR==2 {print int($7 * 100 / $2)}')"
[ "$avail" -lt 8 ] && alert memory "only $avail% of memory is free"

newest="$(find /opt/rasd-backups -name 'rasd-*.dump' -mmin -1560 | wc -l)"
[ "$newest" -eq 0 ] && alert backup "no verified database backup in the last 26 hours"
exit 0
