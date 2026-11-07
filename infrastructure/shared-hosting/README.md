# Shared hosting deploy (rasd.codexai.systems)

Hostinger shared hosting (CloudLinux, no Docker or root). Everything lives in `~/apps/rasd`, outside any public
folder; the domain's `public_html/.htaccess` only points LiteSpeed at the Node app.

| Path | What |
| --- | --- |
| `rasd.env` | production settings and secrets (chmod 600; symlinked as `.env` into `src/backend` and `src/telegram`) |
| `web/` | Next.js standalone build + `app.cjs` (this folder's entry point) |
| `src/backend`, `src/telegram` | Python code |
| `python/`, `venv/` | standalone Python 3.12 and the virtualenv |
| `pg/`, `data/pg` | PostgreSQL 17 binaries and data (Unix socket only, in `run/`) |
| `redis/`, `data/redis.conf` | Redis (Unix socket only, password) |
| `browsers/`, `libs/` | Playwright Chromium + two libraries the host lacks (libatk-bridge, libatspi) |
| `run/`, `logs/` | sockets, pid files, logs of every service |

`app.cjs` serves the site, proxies `/api` and `/telegram/webhook` to Unix sockets, and starts any stopped service
(now and every 20 seconds; also when a proxied request fails). The host caps an account at ~120 threads, so the
worker uses Celery's solo pool, the DB pool is small and Chromium runs single-process (`SCRAPER_BROWSER_ARGS`).
A second solo worker (`notify`, queue `notify`) sends the queued emails and Telegram notifications, so a long
research run never holds them up. Email goes through the Hostinger mailbox (`SMTP_HOST=smtp.hostinger.com`,
`SMTP_PORT=465`, `SMTP_SECURITY=ssl`); the outbox keeps to Admin → Notifications → "Emails per minute".

Thread guard: LiteSpeed leaves old Node instances of every site on the account running (orphaned, parent pid 1),
~11 threads each, until forks fail account-wide. Every 20 seconds the supervisor stops orphaned `lsnode:` /
`next-server` instances once a newer one of the same app folder is 5 minutes old and, above 100 threads, sends a Telegram alert
(hourly at most) to `SUPERVISOR_ALERT_CHAT_ID` in `rasd.env`. Every Node site's `.htaccess` also sets
`UV_THREADPOOL_SIZE 2` and `--v8-pool-size=1` in `NODE_OPTIONS` (11 → 6 threads per instance); Hostinger-built
sites (codexai.systems) may lose these lines on redeploy. `SCRAPER_ACCOUNT_THREAD_CAP=120` in `rasd.env` makes
Chromium wait (`SCRAPER_THREAD_WAIT_SECONDS`, default 10 minutes) for `SCRAPER_BROWSER_THREADS` free threads, and a
launch that aborts for lack of threads is retried after 5/15/30/60/120 s. Social profile reads postponed while
Chromium is busy are retried once at the end of the enrichment stage.

The bot uses long polling (`TELEGRAM_WEBHOOK_URL` empty): the host firewall started resetting Telegram's webhook
calls, and polling only makes outbound requests. After editing `rasd.env`, `touch web/tmp/restart.txt`, because
the supervisor passes the env it read at startup to every service it starts.

The host SIGKILLs every detached process about 61 minutes after it starts. The site process restarts the API,
notify, beat and the bot itself at 55 minutes (SIGTERM, then a fresh start), so in-flight work finishes and the bot
is gone for about a second; the research worker is left to the host's kill and `recover_stalled_runs`.

The supervisor only runs while this app is up. An hPanel cron job (every 5 minutes) also runs it without the site:

```sh
/opt/alt/alt-nodejs22/root/bin/node /home/u960306846/apps/rasd/web/app.cjs --supervise
```

## Redeploy

Backend / bot code (from `ai-lead-hunter/`):

```sh
tar czf - --exclude=__pycache__ backend/app backend/migrations backend/alembic.ini backend/pyproject.toml \
  telegram/bot telegram/main.py | ssh -p 65002 u960306846@178.16.128.8 \
  'cd ~/apps/rasd && tar xzf - -C src && cd src/backend && ../../venv/bin/alembic upgrade head &&
   cd ~/apps/rasd && for s in api worker notify beat bot; do kill $(cat run/$s.pid); done'
```

The supervisor restarts the killed services within a minute (or on the next request).

Site: build the standalone output on Linux/glibc (e.g. `node:24-bookworm-slim`, with
`SITE_URL=https://rasd.codexai.systems`), copy `public/` and `.next/static` into it, extract it into `web/`
(keep `app.cjs` and `tmp/`), then `touch ~/apps/rasd/web/tmp/restart.txt`.
