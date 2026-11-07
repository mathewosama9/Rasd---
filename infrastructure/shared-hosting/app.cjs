// Shared-hosting entry point (Hostinger / LiteSpeed Node.js app). One process does three jobs:
//   1. serves the Next.js site (standalone build in this folder) through Next's request handler;
//   2. proxies /api/* to the FastAPI backend and /telegram/webhook to the bot, both on Unix sockets;
//   3. supervises the backend services (Postgres, Redis, API, Celery worker + beat, Telegram bot): starts any
//      that are not running, now and every 20 seconds. They run detached, so they outlive this process when the
//      host recycles it, and the next request (a visitor or a Telegram update) brings everything back.
// Layout (ROOT = ..): rasd.env, pg/, data/, redis/, venv/, src/backend, src/telegram, run/ (sockets, pids), logs/.
"use strict";
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const { spawn, spawnSync } = require("node:child_process");
const { parseEnv } = require("node:util");

const ROOT = path.resolve(__dirname, "..");
const RUN = path.join(ROOT, "run");
const LOGS = path.join(ROOT, "logs");
const env = {
  PATH: "/usr/local/bin:/usr/bin:/bin",
  HOME: process.env.HOME || "/home/" + (process.env.USER || ""),
  LANG: "C.UTF-8",
  ...parseEnv(fs.readFileSync(path.join(ROOT, "rasd.env"), "utf8")),
  LD_LIBRARY_PATH: path.join(ROOT, "libs"),
  PYTHONUNBUFFERED: "1",
};
const API_SOCK = path.join(RUN, "api.sock");
const BOT_SOCK = path.join(RUN, "bot.sock");
const venv = (bin) => path.join(ROOT, "venv", "bin", bin);
const backend = path.join(ROOT, "src", "backend");

function alive(pidFile, needle) {
  try {
    const pid = parseInt(fs.readFileSync(pidFile, "utf8").split("\n")[0], 10);
    process.kill(pid, 0);
    const cmd = fs.readFileSync(`/proc/${pid}/cmdline`, "utf8");
    return cmd.includes(needle);
  } catch {
    return false;
  }
}

function launch(name, cmd, args, cwd, extra = {}) {
  const log = fs.openSync(path.join(LOGS, `${name}.log`), "a");
  const child = spawn(cmd, args, { cwd, env: { ...env, ...extra }, detached: true, stdio: ["ignore", log, log] });
  fs.writeFileSync(path.join(RUN, `${name}.pid`), String(child.pid));
  child.unref();
  fs.closeSync(log);
  console.log(`[supervisor] started ${name} (pid ${child.pid})`);
}

const SERVICES = [
  {
    name: "postgres",
    up: () => alive(path.join(ROOT, "data", "pg", "postmaster.pid"), "postgres"),
    start: () =>
      spawnSync(path.join(ROOT, "pg", "bin", "pg_ctl"), ["-D", path.join(ROOT, "data", "pg"), "-l",
        path.join(LOGS, "postgres.log"), "-w", "-t", "30", "start"], { env, stdio: "ignore" }),
  },
  {
    name: "redis",
    up: () => alive(path.join(RUN, "redis.pid"), "redis-server"),
    start: () => spawnSync(path.join(ROOT, "redis", "redis-server"), [path.join(ROOT, "data", "redis.conf")],
      { env, stdio: "ignore" }),
  },
  {
    name: "api",
    rotate: path.join(RUN, "api.pid"),
    up: () => alive(path.join(RUN, "api.pid"), "uvicorn"),
    start: () => {
      fs.rmSync(API_SOCK, { force: true });
      launch("api", venv("uvicorn"), ["app.main:app", "--uds", API_SOCK, "--proxy-headers",
        "--forwarded-allow-ips", "*", "--no-access-log"], backend);
    },
  },
  {
    name: "worker",
    up: () => alive(path.join(RUN, "worker.pid"), "celery"),
    // solo pool: one process, few threads (the host caps threads per account).
    start: () => launch("worker", venv("celery"), ["-A", "app.workers.celery_app", "worker", "-Q",
      "research,default", "--pool", "solo", "--without-gossip", "--without-mingle", "-l", "info"], backend),
  },
  {
    name: "notify",
    rotate: path.join(RUN, "notify.pid"),
    up: () => alive(path.join(RUN, "notify.pid"), "celery"),
    // Emails and Telegram messages: kept off the research worker, which can be busy with one long run.
    start: () => launch("notify", venv("celery"), ["-A", "app.workers.celery_app", "worker", "-Q", "notify",
      "--pool", "solo", "--without-gossip", "--without-mingle", "-n", "notify@%h", "-l", "info"], backend),
  },
  {
    name: "beat",
    rotate: path.join(RUN, "beat.pid"),
    up: () => alive(path.join(RUN, "beat.pid"), "celery"),
    start: () => launch("beat", venv("celery"), ["-A", "app.workers.celery_app", "beat", "-l", "info", "-s",
      path.join(ROOT, "data", "celerybeat-schedule"), "--pidfile", ""], backend),
  },
  {
    name: "bot",
    rotate: path.join(RUN, "bot.pid"),
    up: () => alive(path.join(RUN, "bot.pid"), "main.py"),
    start: () => {
      fs.rmSync(BOT_SOCK, { force: true });
      launch("bot", venv("python"), ["main.py"], path.join(ROOT, "src", "telegram"));
    },
  },
];

// The account shares ~120 threads across all its sites. LiteSpeed starts a fresh Node instance whenever it loses
// track of one, and the old instance idles forever holding ~11 threads, until forks fail on every site. So, for
// every site on the account, stop orphaned instances (parent pid 1) once a newer one per app folder has run a few
// minutes.
const INSTANCE = /^(lsnode:|next-server)/;
const SETTLE_SECONDS = 300;
const CLK_TCK = 100;
const THREAD_ALERT = 100;
const ALERT_STAMP = path.join(RUN, "thread-alert.stamp");

function accountProcs() {
  const uid = process.getuid();
  const out = [];
  for (const d of fs.readdirSync("/proc")) {
    if (!/^\d+$/.test(d)) continue;
    try {
      if (fs.statSync(`/proc/${d}`).uid !== uid) continue;
      const stat = fs.readFileSync(`/proc/${d}/stat`, "utf8");
      const f = stat.slice(stat.lastIndexOf(")") + 2).split(" "); // f[0] is field 3 of proc(5)
      out.push({ pid: +d, ppid: +f[1], threads: +f[17], start: +f[19] / CLK_TCK,
        cmd: fs.readFileSync(`/proc/${d}/cmdline`, "utf8") });
    } catch {
      // exited meanwhile
    }
  }
  return out;
}

function reapStaleInstances(procs) {
  const uptime = parseFloat(fs.readFileSync("/proc/uptime", "utf8"));
  const groups = new Map();
  for (const p of procs) {
    if (!INSTANCE.test(p.cmd)) continue;
    try {
      const cwd = fs.readlinkSync(`/proc/${p.pid}/cwd`);
      if (!groups.has(cwd)) groups.set(cwd, []);
      groups.get(cwd).push(p);
    } catch {
      // exited meanwhile
    }
  }
  for (const [cwd, ps] of groups) {
    if (ps.length < 2) continue;
    const pids = new Set(ps.map((p) => p.pid));
    if (ps.some((p) => pids.has(p.ppid))) continue; // a launcher and its own server, not duplicates
    ps.sort((a, b) => b.start - a.start);
    if (uptime - ps[0].start < SETTLE_SECONDS) continue; // let the newest prove itself first
    for (const p of ps.slice(1)) {
      if (p.pid === process.pid) continue; // the newer instance's supervisor will stop this one
      if (p.ppid !== 1) continue; // still managed by LiteSpeed (it may run several under load): leave it
      try {
        process.kill(p.pid, "SIGTERM");
        p.threads = 0;
        console.log(`[supervisor] stopped stale instance of ${cwd} (pid ${p.pid})`);
      } catch {
        // already gone
      }
    }
  }
}

// Telegram alert to SUPERVISOR_ALERT_CHAT_ID when the account stays near its cap, at most once an hour.
function alertIfCrowded(threads) {
  const chat = env.SUPERVISOR_ALERT_CHAT_ID;
  if (threads <= THREAD_ALERT) return;
  console.warn(`[supervisor] account at ${threads} threads`);
  if (!chat || !env.TELEGRAM_BOT_TOKEN) return;
  try {
    if (Date.now() - fs.statSync(ALERT_STAMP).mtimeMs < 3600000) return;
  } catch {
    // never alerted
  }
  fs.writeFileSync(ALERT_STAMP, String(threads));
  fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/sendMessage`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ chat_id: chat, text: `⚠️ Hosting account at ${threads} threads (cap ~120). Sites may start failing.` }),
  }).catch((err) => console.error("[supervisor] thread alert failed:", err.message));
}

function guardThreads() {
  try {
    const procs = accountProcs();
    reapStaleInstances(procs);
    alertIfCrowded(procs.reduce((n, p) => n + p.threads, 0));
  } catch (err) {
    console.error("[supervisor] thread guard failed:", err);
  }
}

// The host SIGKILLs every detached process about 61 minutes after it starts. Services marked `rotate` are
// restarted by us first, at 55 minutes: SIGTERM lets them finish the request or update in hand, then a fresh one
// starts at once. The bot polls, so Telegram holds messages for those seconds and none is lost. The research
// worker is not rotated: it may be mid-run, and recover_stalled_runs picks a killed run up again.
const ROTATE_AFTER = 55 * 60;
let rotating = false; // only the long-running site process rotates, never a one-off --supervise pass

function processAge(pid) {
  const stat = fs.readFileSync(`/proc/${pid}/stat`, "utf8");
  const start = +stat.slice(stat.lastIndexOf(")") + 2).split(" ")[19] / CLK_TCK;
  return parseFloat(fs.readFileSync("/proc/uptime", "utf8")) - start;
}

function rotate(s) {
  const lock = path.join(RUN, `rotate-${s.name}.lock`);
  let pid;
  try {
    pid = parseInt(fs.readFileSync(s.rotate, "utf8"), 10);
    if (processAge(pid) < ROTATE_AFTER) return;
    fs.mkdirSync(lock); // another site instance may be rotating it already
  } catch {
    try {
      if (Date.now() - fs.statSync(lock).mtimeMs > 60000) fs.rmSync(lock, { recursive: true, force: true });
    } catch {
      // no lock
    }
    return;
  }
  console.log(`[supervisor] restarting ${s.name} before the host kills it (pid ${pid})`);
  try {
    process.kill(pid, "SIGTERM");
  } catch {
    // already gone
  }
  const began = Date.now();
  const timer = setInterval(() => {
    let gone = false;
    try {
      process.kill(pid, 0);
    } catch {
      gone = true;
    }
    if (!gone && Date.now() - began < 15000) return;
    clearInterval(timer);
    try {
      if (!gone) process.kill(pid, "SIGKILL");
      if (!s.up()) s.start(); // a supervisor pass may have started it meanwhile
    } catch (err) {
      console.error(`[supervisor] ${s.name} failed to restart:`, err);
    } finally {
      fs.rmSync(lock, { recursive: true, force: true });
    }
  }, 250);
}

const LOCK = path.join(RUN, "supervisor.lock");
function supervise() {
  try {
    fs.mkdirSync(LOCK); // atomic: only one app process supervises at a time
  } catch {
    try {
      if (Date.now() - fs.statSync(LOCK).mtimeMs < 120000) return;
      fs.rmSync(LOCK, { recursive: true, force: true }); // stale lock from a killed process
      fs.mkdirSync(LOCK);
    } catch {
      return;
    }
  }
  try {
    guardThreads();
    for (const s of SERVICES) {
      if (!s.up()) {
        try {
          s.start();
        } catch (err) {
          console.error(`[supervisor] ${s.name} failed to start:`, err);
        }
      } else if (rotating && s.rotate) {
        rotate(s);
      }
    }
  } finally {
    fs.rmSync(LOCK, { recursive: true, force: true });
  }
}

// The visitor's address is the last X-Forwarded-For entry: LiteSpeed appends it, while anything before it came
// from the visitor and can be forged. The API trusts this header (uvicorn --forwarded-allow-ips on its socket,
// which only this process can reach), so it is rebuilt here with that single trusted address.
function clientIp(req) {
  const chain = String(req.headers["x-forwarded-for"] || "")
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
  return chain.length ? chain[chain.length - 1] : req.socket.remoteAddress || "";
}

function proxy(req, res, socketPath) {
  const headers = { ...req.headers, "x-forwarded-proto": "https", "x-forwarded-for": clientIp(req) };
  delete headers.forwarded;
  delete headers["x-real-ip"];
  const upstream = http.request({ socketPath, path: req.url, method: req.method, headers }, (up) => {
    res.writeHead(up.statusCode || 502, up.headers);
    up.pipe(res);
  });
  upstream.on("error", () => {
    supervise();
    if (!res.headersSent) res.writeHead(503, { "content-type": "application/json", "retry-after": "5" });
    res.end('{"error":{"code":"starting","message":"Rasd is starting, please retry in a few seconds"}}');
  });
  req.pipe(upstream);
}

async function main() {
  fs.mkdirSync(RUN, { recursive: true });
  fs.mkdirSync(LOGS, { recursive: true });
  rotating = true;
  supervise();
  // The host SIGKILLs detached processes about hourly; check often so the bot and API are back within seconds.
  setInterval(supervise, 20000).unref();

  // Next.js: the standalone build's own server.js holds the serialized config; reuse it with Next's handler.
  const source = fs.readFileSync(path.join(__dirname, "server.js"), "utf8");
  const config = JSON.parse(source.match(/const nextConfig = (\{.*\})\n/)[1]);
  process.env.NODE_ENV = "production";
  process.env.__NEXT_PRIVATE_STANDALONE_CONFIG = JSON.stringify(config);
  process.chdir(__dirname);
  const next = require("next");
  const app = next({ dev: false, dir: __dirname, conf: config, hostname: "localhost", port: 3000 });
  await app.prepare();
  const handle = app.getRequestHandler();

  http
    .createServer((req, res) => {
      if (req.url.startsWith("/api/")) return proxy(req, res, API_SOCK);
      if (req.url.startsWith("/telegram/webhook")) return proxy(req, res, BOT_SOCK);
      return handle(req, res);
    })
    .listen(process.env.PORT || 3000, () => console.log("[rasd] listening"));
}

// `node app.cjs --supervise` (hPanel cron, every few minutes): one supervisor pass without the site, so the
// thread guard and the services keep running even while nobody visits and LiteSpeed has stopped this app.
if (process.argv.includes("--supervise")) {
  fs.mkdirSync(RUN, { recursive: true });
  fs.mkdirSync(LOGS, { recursive: true });
  supervise();
} else {
  main().catch((err) => {
    console.error(err);
    process.exit(1);
  });
}
