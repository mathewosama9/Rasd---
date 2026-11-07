# Remote browser (VPS)

The shared hosting account cannot hold Chromium: it needs about 64 threads and the account is capped at 120, with
50-76 already in use. This VPS runs Chromium; the research worker opens pages on it over `wss://` through
`SCRAPER_BROWSER_ENDPOINT`. Access is the secret in the URL (`.env` on the VPS, chmod 600).

1. Point an A record for the subdomain at the VPS.
2. Copy this folder to the VPS and run `./setup.sh <subdomain>` as root.
3. Put the printed `SCRAPER_BROWSER_ENDPOINT` in `rasd.env`, then `touch web/tmp/restart.txt`.

The image tag and the `playwright@` version in `compose.yml` must match the worker's playwright (now 1.64.1). After
upgrading playwright on the worker, change both and run `docker compose up -d`.
