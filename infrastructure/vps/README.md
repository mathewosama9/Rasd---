# VPS deploy (Hostinger KVM 4, Ubuntu 24.04)

Docker project `rasd` in `/opt/rasd`, with `COMPOSE_FILE` set in `.env`, so plain `docker compose ...` works there.
Caddy is the only public entry point. The worker runs Chromium itself, so the hosting thread cap no longer applies.

| File | What |
| --- | --- |
| `docker-compose.vps.yml` | overlay: names, limits, Postgres tuning, 3 API processes, `notify` worker, Caddy |
| `Caddyfile` | HTTPS and routing, `www` redirect; `SITE_ADDRESS` in `.env` is the domain |
| `harden.sh` | SSH keys only, fail2ban, firewall, security updates, swap, sysctl, cron jobs |
| `backup.sh` | daily `pg_dump` at 02:00 to `/opt/rasd-backups`, restored into a throwaway database to prove it, kept 14 days, same disk |
| `watchdog.sh` | every minute: restarts unhealthy containers, brings the stack back if the site stops answering, frees disk, alerts on Telegram (`ALERT_TELEGRAM_CHAT_ID` in `.env`), log in `/var/log/rasd-watchdog.log` |

The telegram service has the `bot` profile: one token cannot be polled from two servers, so start it with
`docker compose --profile bot up -d` only after the old server's bot is stopped.

The worker has low CPU priority and a memory limit, so scraping cannot slow or kill the site; under memory pressure
the kernel kills scrapers before Postgres and Redis. Security updates install by themselves, and a kernel update
reboots at 02:30 UTC; services come back on their own and `recover_stalled_runs` resumes a running campaign.
Images are not updated automatically: a surprise major version is a bigger risk than a planned update.

Deploy: copy the code to `/opt/rasd` without replacing `.env`, then `docker compose up -d --build`.
After changing `FRONTEND_URL`, rebuild the frontend too (the site URL is baked in at build time).
