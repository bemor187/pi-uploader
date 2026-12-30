# Pi Uploader Cluster

A six-Pi stack (plus one spare Pi 4). At its core is a headless upload system for TikTok, Instagram, Clapper and X:
Grokbot / Claude Code POST a video (or image/text for X) to **brain**, which queues it and hands it to the right lane.
Once brain accepts the job, nothing else needs to stay on. Around it sit a static web host
(**web**) and an always-on AI tasker that watches everything (**overseer**). Setup, logins and day-to-day running are all done from a phone.

| Host | Model | Role | Service | Port |
|---|---|---|---|---|
| brain | Pi 5 4GB | API + SQLite queue + dispatcher, behind nginx | `uploader-brain` | 80 (nginx) → 8000 |
| tiktok | Pi 4 4GB | Playwright Chromium → TikTok Studio web | `uploader-lane@tiktok` | 8100 |
| insta | Pi 4 4GB | Playwright Chromium → instagram.com Reels | `uploader-lane@insta` | 8100 |
| clapper | Pi 4 4GB | ADB → Clapper app on Pixel 3a | `uploader-lane@clapper` | 8100 |
| clapper | Pi 4 4GB | Playwright Chromium → x.com | `uploader-lane-x` | 8101 |
| web | Pi 5 4GB | nginx static host: HTML games + files | `nginx` | 80 |
| overseer | Pi 5 4GB | AI tasker (Ollama router) + cluster monitor/alerts | `overseer`, `ollama` | 8200 (11434 localhost only) |
| overseer | Pi 5 4GB | Job-lead collector (read-only jobkit intake) | `jobcollector`, `jobcollector-run.timer` | 8300 |

Every Pi runs Raspberry Pi OS Lite 64-bit, and each one's Tailscale hostname is its role name.

Everything except SSH is firewalled (ufw) to the `tailscale0` interface.
The job queue uses SQLite rather than Redis: one less daemon, and it survives reboots.

## 1. Set up each Pi (brain first), no other computer needed

SSH into the Pi from your phone (any SSH app, e.g. Termius, to `<user>@brain.local` on home Wi-Fi)
or use its own keyboard and monitor. Then run:

```bash
curl -fsSL https://raw.githubusercontent.com/bemor187/pi-uploader/main/scripts/bootstrap.sh | sudo bash -s brain
```

The script installs everything and prints a Tailscale login URL. Open it on your phone to join the Pi.
It turns on **Tailscale SSH** and sets up the role's software, `/etc/uploader.env`, the systemd unit and the firewall.
After that, any tailnet device (phone included) can reach `ssh <user>@brain` with no keys to copy.

**brain prints `API_TOKEN` and `LANE_TOKEN`. Save both** (a password manager on your phone works).
Give the lanes the same LANE_TOKEN:

```bash
curl -fsSL https://raw.githubusercontent.com/bemor187/pi-uploader/main/scripts/bootstrap.sh | sudo LANE_TOKEN=<from brain> bash -s tiktok
```

Do the same for `insta` and `clapper`. `web` needs no token (`... | sudo bash -s web`),
and overseer takes brain's API_TOKEN (section 4b). To update later, re-run the same line; it pulls the latest code and keeps your config.
Health check from the phone's browser (Tailscale on): `http://brain/health`.

Turn on MagicDNS in the Tailscale admin console so `brain`, `tiktok` and the other hostnames resolve.
Disable key expiry for all the Pis there too.

## 2. Log the browser lanes in, from your phone

On your phone (Tailscale connected), open:

```
http://tiktok:8100/login?token=<LANE_TOKEN>
```

The Pi starts a real Chromium window and streams it to your phone's browser (noVNC).
Log in normally, 2FA included, then open `http://tiktok:8100/login/done?token=<LANE_TOKEN>` to close it.
The session stays in the Pi's browser profile across reboots. Do the same at `http://insta:8100/login?...` and at `http://clapper:8101/login?...` for X.
Uploads pause while a login window is open, and it closes on its own after 15 minutes.

Verify at `http://tiktok:8100/check?token=<LANE_TOKEN>`; it should show `"logged_in": true`.
Repeat the login whenever a platform logs you out. The `/status` of failed jobs will say "not logged in".

If a site blocks headless Chromium, set `HEADLESS=0` in `/etc/uploader.env` and re-run setup.
The lane then runs a real browser inside a virtual display (xvfb).

## 3. Clapper phone (Pixel 3a)

1. On the phone: Developer options → **USB debugging** on. Connect it to the clapper Pi with a USB data cable.
   It needs USB debugging, not USB tethering.
2. On the Pi, run `adb devices` and accept the "Allow USB debugging" prompt on the phone (tick *Always allow*).
3. Remove the screen lock PIN, or set Screen lock to None, so the lane can wake and unlock the phone.
4. `curl -H "Authorization: Bearer $LANE_TOKEN" http://clapper:8100/check` shows whether Clapper is installed.
   It also lists candidate package names. Put the right one in `CLAPPER_PACKAGE` and run `sudo systemctl restart uploader-lane@clapper`.
5. **Map Clapper's screens automatically** (never posts):
   `cd /opt/uploader && ./venv/bin/python -m lanes.clapper.explore --apply`
   It records a test clip on the phone, walks Clapper's screens up to the Post button, and saves the steps.
   If it gets stuck, it writes a report to `~/uploader-work/clapper-explore.txt`. To calibrate by hand instead: Clapper's screens aren't documented, so `lanes/clapper/clapper_flow.json` is a first guess.
   Step through one post by hand, running this on each screen:
   `cd /opt/uploader && ./venv/bin/python -m lanes.clapper.dump_ui`
   Then edit the matches in `/opt/uploader/lanes/clapper/clapper_flow.json` to fit.
   Notes from calibrating (2026-11-22): Clapper registers no video share handler, so the lane launches the app and the flow goes
   **+ → Video → Upload → newest video → Next → Next → caption → Post**, matched by resource id. Turn off any other accessibility
   service on the phone (auto-clickers etc.). They make `uiautomator dump` fail with "null root node", and the lane can't see the screen.
6. Optional: install [ADBKeyBoard](https://github.com/senzhk/ADBKeyBoard) and set it as the default keyboard so captions keep emoji.
   Without it, non-ASCII characters are dropped.

### 3b. X lane (Playwright on clapper, port 8101)

X posts from Chromium on the clapper Pi. The Pixel stays on the Clapper app. After `update.sh` on clapper:

```bash
sed -e "s/__USER__/bemor/" -e "s|__LAUNCHER__ ||" \
  /opt/uploader/systemd/uploader-lane-x.service | sudo tee /etc/systemd/system/uploader-lane-x.service
sudo systemctl daemon-reload
sudo systemctl enable --now uploader-lane-x
curl -H "Authorization: Bearer $LANE_TOKEN" http://clapper:8101/check
```

`check` reports `"logged_in": true` once a session exists. Log in from your PC with `python scripts/export-login.py x`, or use the noVNC login page in section 2 at `http://clapper:8101/login?token=<LANE_TOKEN>`. Selectors are in `lanes/x/x_flow.json`. See `lanes/x/README.md`.

## 4. Submitting jobs (Grokbot / Claude Code)

```bash
curl -X POST http://brain/upload \
  -H "Authorization: Bearer $API_TOKEN" \
  -F "file=@clip.mp4" \
  --form-string "caption=New drop 🔥 #fyp" \
  -F "platform=tiktok,insta,clapper" \
  -F "callback_url=http://optional-webhook/endpoint"
# -> {"jobs":[{"job_id":"a1b2c3d4e5f6","platform":"tiktok"}, ...]}  (plus "job_id" when one platform)

curl -H "Authorization: Bearer $API_TOKEN" http://brain/status/a1b2c3d4e5f6
# status: queued | running | done | failed, with detail

curl -H "Authorization: Bearer $API_TOKEN" http://brain/jobs
curl -X POST -H "Authorization: Bearer $API_TOKEN" http://brain/retry/a1b2c3d4e5f6

# X: text only, up to 4 images + text, a reply or a quote. reply_to and quote are only valid with platform=x.
# Use --form-string for caption and reply_to: with -F, a caption that starts with @ is read as a file.
curl -X POST http://brain/upload -H "Authorization: Bearer $API_TOKEN" \
  --form-string "caption=Hello from the stack" --form-string "platform=x"
curl -X POST http://brain/upload -H "Authorization: Bearer $API_TOKEN" \
  -F "file=@photo.jpg" --form-string "caption=Nice shot" --form-string "platform=x"
curl -X POST http://brain/upload -H "Authorization: Bearer $API_TOKEN" \
  --form-string "caption=Agreed" --form-string "platform=x" \
  --form-string "reply_to=https://x.com/user/status/1234567890"
curl -X POST http://brain/upload -H "Authorization: Bearer $API_TOKEN" \
  -F "file=@slide-1.png" -F "file=@slide-2.png" --form-string "caption=Two slides" --form-string "platform=x"
curl -X POST http://brain/upload -H "Authorization: Bearer $API_TOKEN" \
  --form-string "caption=Scoreboard" --form-string "platform=x" \
  --form-string "quote=https://x.com/user/status/1234567890"
# Read-only: an X post's views and replies.
curl -s -H "Authorization: Bearer $API_TOKEN" "http://brain/x/replies?status=1234567890"
# media_url (repeatable) makes brain fetch the file itself, only from hosts in MEDIA_URL_HOSTS.
# X jobs start as "draft" and post only after you approve them on http://web/queue/ (see lanes/x/README.md).
# A done X job's /status has post_id and post_url; send post_url as the next reply_to to chain posts.
# X captions over X_MAX_CHARS (default 280, links count 23) get a 400 at /upload.
```

`http://brain` works for anything on your tailnet.

### Submitting from outside the tailnet (cloud agents)
If the agent runs somewhere that can't join Tailscale, expose brain over public HTTPS with Tailscale Funnel:
first enable HTTPS and Funnel for brain in the Tailscale admin console, then on brain run `sudo FUNNEL=1 ~/pi-uploader/scripts/setup.sh brain`.
The endpoint becomes `https://brain.<tailnet>.ts.net/upload`, and API_TOKEN is required on every request.
The lanes, noVNC and SSH stay tailnet-only.

### Retry behaviour (no double posts)
- Lane unreachable: brain retries automatically with backoff (30s, 60s, … up to 5 attempts).
- Lane reachable but the result is unclear (timeout, brain restarted mid-job): marked `failed`
  with a note to check the platform. It never auto-reposts. Use `/retry` once you've checked.
- Failed jobs keep their media on brain, so `/retry` works without re-uploading.

## 4b. Overseer (AI tasker + monitor)

```bash
curl -fsSL https://raw.githubusercontent.com/bemor187/pi-uploader/main/scripts/bootstrap.sh | sudo API_TOKEN=<brain's API_TOKEN> bash -s overseer
```

This installs Ollama, which listens on `127.0.0.1:11434` only and keeps one model loaded and one request at a time, with a 30m keep-alive.
It pulls `qwen2.5:1.5b`, starts `overseer` on :8200 and prints a **TASK_TOKEN**. Then edit `/etc/uploader.env`:

```
AGENTS=garlic=openai:http://192.168.1.200:8080|Qwen3.5-9B,msi=openai:http://msi:1234|qwen2.5-coder-7b-instruct-abliterated,local=ollama:http://127.0.0.1:11434|qwen2.5:1.5b
ALERT_URL=https://ntfy.sh/<your-long-random-topic>
BRAIN_URL=http://brain
```

and run `sudo systemctl restart overseer`. `garlic` is GarlicLLM on the PS4 (OpenAI-compatible, LAN). `msi` is LM Studio on the MSI (OpenAI-compatible, over Tailscale). LM Studio must serve on the network: Developer → Server Settings → Serve on Local Network, or `lms server start --port 1234 --bind 0.0.0.0` (or set `LMS_SERVER_HOST=0.0.0.0`). The MSI's Wi-Fi is a Public network in Windows, so port 1234 is reachable over Tailscale only. Pin a model **stored on the MSI** (`lms ls`, DEVICE = Local): LM Link also lists the Mac's models on this server, and the Mac lane is separate. Pick one that fits 16 GB RAM / 2 GB GPU (gemma4:26b does not).

- `POST http://overseer:8200/task` with `Authorization: Bearer $TASK_TOKEN` and `{"prompt": "..."}`. Tasks go to garlic first, then the MSI, then the local model. A direct call also appends a savings row (lengths and outcome only). The delegate sends `X-Ledger: skip` and forwards its own row to `POST /ledger`, so the same job is not counted twice.
- `GET /savings` (same token) returns the Pulse totals: jobs, tokens kept off paid, an API-equivalent dollar estimate, DeepSeek dollars, per-caller rows, and a `lanes` score for mac, ps4, msi, free, and deepseek. The score is `(pass+1)/(runs+2)` over that lane's last 50 tries. Under 10 pass/fail runs the verdict is `trial`; below 0.7 it is `probation`; below 0.5 it is `retired`. It never returns prompt text. `POST /ledger` appends one record, or `{"records":[...]}`. A repeated `job_id` is ignored. `{"record":"reset","lane":"mac"}` clears that lane's score from then on. Old rows stay in the file.
  Add `"agent": "msi"` (and optionally `"model"`) to pin a task to one agent.
  Local agents answer **one request at a time** (the PS4 chokes on two). A cloud agent answers several at once: groq 5, nvidia 2, and any other keyed agent 2. `AGENT_SLOTS=groq=5,nvidia=2` overrides a cloud cap. A name without `key=` stays at one. Send `"wait": false` to skip an agent whose slots are full: you get HTTP **409** if every agent tried was busy.
  An OpenAI agent may carry `key=ENV_NAME` (an environment variable name, never the secret). Those agents are **pinned only**. An unpinned `/task` will not send a prompt to them, because Gemini, Groq, Cloudflare Workers AI, NVIDIA, and OpenRouter `:free` may use prompts for training. HTTP **429** (or an explicit quota error) cools that agent down and is not stored as a failed task. A bare HTTP 403 stays a real failure. Gemini's base URL is `.../v1beta/openai` and is not given an extra `/v1`. OpenRouter models must end in `:free`. Cloudflare chat is that same OpenAI path (`.../accounts/<account-id>/ai/v1/chat/completions`). `GET .../ai/v1/models` is HTTP 405, so the health probe uses `GET .../ai/models/search?task=Text%20Generation&per_page=100` and keeps a name that starts with `@cf/` instead of the search UUID. The account id is written into the AGENTS URL at deploy time and is not stored in this repo. NVIDIA is `https://integrate.api.nvidia.com/v1` with no extra path.
- `http://overseer:8200/` shows the status page. `/health` returns JSON. `/digest?token=$TASK_TOKEN` gives a plain-English summary from the first healthy agent (`DIGEST_AGENT=<name>` pins one).
- Every 60s it checks each agent (skipping one whose chat slots are full), brain, the three lanes, and the hosts in `SITES` (web by default). It sends an ntfy alert when one goes down (2 failed checks in a row) or comes back up, and for each newly failed upload.
- Auto-retry happens **once per job**, and only when brain says `lane unreachable:`. That means the lane never got the video, so it can't have been posted. Any other failure is alert-only.
- **Fleet over SSH** (`overseer/fleet.py`). overseer runs as `bemor` and logs into every other Pi with a dedicated OpenSSH key, by Tailscale IP, not with Tailscale SSH. A tailnet rule left in "check" mode used to make the poll wait for a browser and then keep serving old disk and temperature numbers. The key is `~/.ssh/overseer_fleet` (no passphrase). Install or repair it with `scripts/setup-fleet-ssh.sh` on overseer. That script does not turn Tailscale SSH off.
  Every 5 min it checks `ssh:<host>` and `os:<host>` (disk, memory, temperature, under-voltage/throttling, failed or inactive role units). `GET /fleet` includes `last_ok` (epoch of the last successful check) and `stale` (true when that success is older than two poll intervals, or has never happened). A stale host does not include the old disk, temperature, or memory figures. SSH failures are classed as `tailscale_ssh_check_mode`, `timeout`, `auth_denied`, `host_unreachable`, or `ssh_failed`, and ntfy fires once when that class changes. Check-mode text often contains a one-time URL; that URL is not stored or alerted.
  Every 6 h it calls each lane's `/check` as `login:<lane>`: TikTok/Instagram logged in, and clapper's Pixel attached with Clapper installed. It reads `LANE_TOKEN` from brain.
  Each of these alerts like the other checks. `AUTO_RESTART=1` lets it restart a role's units when that role's health is down but its Pi still answers SSH. This is off by default because a restart mid-post can leave a half-made post.
- `AUTO_REPAIR=1` (also off by default) is the narrower switch. It restarts a unit only when systemd says it is `inactive` or `failed` and the lane is not busy, at most 3 times an hour. It reruns a backup whose newest copy is older than 36 hours, and past 90% disk it vacuums the journal, runs `apt-get clean`, and deletes debug screenshots older than 14 days. It does not reboot a Pi, edit `/etc/uploader.env`, or delete profiles, the queue, or files you put on web.
- When TikTok or Instagram fails two flow steps in a row, brain pauses that lane (jobs stay queued). Overseer classifies the failure on the local models first (Ollama, then garlic, then the MSI), then asks garlic, Gemini Flash, Groq, an OpenRouter `:free` model, and DeepSeek, in that order, for a corrected `tiktok_flow.json` or `insta_flow.json`. It dry-runs the patch on the lane, stopping before Post or Share, and opens a pull request. It does not merge and it does not post. After a merge it runs `update.sh` on that lane and resumes the lane only when `update.sh` exits 0. A failed update leaves the lane paused. A login failure is not repaired this way. Claude is not called. Every action is logged and sent to ntfy. `GET /repairs` shows the log.
- `GET /fleet` (TASK_TOKEN) returns every Pi's latest OS snapshot. `POST /fleet/<host>/<action>` runs one fixed action: `status`, `logs` (`?lines=`), `check`, `restart` (that Pi's role units), `update` (`update.sh`), `reboot`.
  There is no free-form command. `restart`, `update` and `reboot` are refused on overseer itself.

## 4d. Job-lead collector (on overseer)

A lightweight collector that runs **on the overseer Pi** beside the AI tasker. It does not use Ollama, does not bind :8200, and does not restart `overseer` or `ollama`. Three times a day (07:00, 12:00, 18:00 America/New_York, plus a random delay) it runs jobkit's read-only intake tools, writes leads to an outbox, and serves them on :8300. It never applies, never writes `application_log.csv` or `processed_alerts.json`, and never scores beyond jobkit's `bulk_triage` prefilter.

```bash
# On the overseer Pi, after overseer itself is already set up:
curl -fsSL https://raw.githubusercontent.com/bemor187/pi-uploader/main/scripts/bootstrap.sh | sudo bash -s jobs
```

Re-running the line is safe: it refreshes collector code and the pinned jobkit clone, and it leaves `/etc/jobcollector.env` and the workspace alone. After merge, that curl uses `main`. Before merge, check out the PR branch on overseer and run `sudo ~/pi-uploader/scripts/setup.sh jobs`. Do not run `update.sh` on overseer just to install this role if that Pi is holding unmerged overseer files.

1. Copy your jobkit workspace onto the Pi (mode 700, owned by `jobcollector`). From the machine that holds the workspace:

```bash
sudo rsync -a --chmod=D700,F600 /path/to/job-search/ bemor@overseer:/tmp/job-search/
ssh bemor@overseer 'sudo rsync -a /tmp/job-search/ /var/lib/jobcollector/job-search/ && sudo chown -R jobcollector:jobcollector /var/lib/jobcollector && sudo chmod 700 /var/lib/jobcollector /var/lib/jobcollector/job-search && sudo rm -rf /tmp/job-search'
```

The workspace must already be a finished jobkit setup (`.jobbot-root`, confirmed profile, `application_log.csv`). The collector reads that log for dedup and never writes it.

2. Gmail read-only access. Pick one mode and put the values in `/etc/jobcollector.env` (mode 600). Do not commit them.

- **IMAP:** Google Account → Security → App passwords. Set `GMAIL_MODE=imap`, `GMAIL_IMAP_USER`, `GMAIL_IMAP_APP_PASSWORD`. The collector uses `SELECT` readonly and `BODY.PEEK[]`, so messages stay unread.
- **Gmail API:** create an OAuth client, grant only `https://www.googleapis.com/auth/gmail.readonly`, and store `GMAIL_MODE=api`, `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `GMAIL_REFRESH_TOKEN`.

Leave `GMAIL_MODE=off` to skip mail and still scan ATS boards and LinkedIn guest listings.

3. Edit the env file and restart only the collector:

```bash
sudo nano /etc/jobcollector.env
sudo systemctl restart jobcollector
```

4. Verify over Tailscale (from any tailnet machine):

```bash
curl -fsS http://overseer:8300/health
# {"ok": true, "role": "jobs"}

TOKEN=$(ssh bemor@overseer 'sudo grep -m1 ^JOBS_READ_TOKEN= /etc/jobcollector.env | cut -d= -f2-')
curl -fsS -H "Authorization: Bearer $TOKEN" http://overseer:8300/runs
curl -fsS -H "Authorization: Bearer $TOKEN" "http://overseer:8300/leads"
curl -fsS -H "Authorization: Bearer $TOKEN" "http://overseer:8300/leads?since=2026-12-30T00:00:00Z"
# without the token, /runs and /leads return 401
curl -s -o /dev/null -w '%{http_code}\n' http://overseer:8300/leads
```

A first collection can be started by hand with `sudo systemctl start jobcollector-run.service`. `GET /runs` shows each step's status and exit code. LinkedIn exit code 3 means rate limited: that step stops and is not retried in the same run. The server never serves the resume, standard answers, credentials, or env contents.

### e-paper status screen (optional)

A Waveshare 2.13" e-paper on overseer's GPIO header shows one row per Pi: **PI** (answers SSH), **OS** (disk/mem/temp/power), **AP** (its service) and **LG** (login/phone), with the issues on the right and the time in the header.
If the time stops moving, overseer itself is down, since e-paper keeps its last image with no power.
```bash
sudo ~/pi-uploader/scripts/setup-epaper.sh            # packages, SPI, driver; service stays off
# power off, plug the display onto the header, boot, then:
sudo ~/pi-uploader/scripts/setup-epaper.sh --enable
python3 /opt/uploader/overseer/epaper.py --png /tmp/e.png   # preview without a display
```
Set `EPD_DRIVER` in `/etc/uploader.env` to match the version on the display's sticker (default `epd2in13_V4`; also `epd2in13_V2`, `_V3`, `epd2in13b_V4`), then re-run setup.
`EPAPER_ROTATE=180` flips the image if the display is mounted upside down. It redraws when something changes and at least every 15 min.

## 4c. web (PI//GRID hub, games + files)

```bash
curl -fsSL https://raw.githubusercontent.com/bemor187/pi-uploader/main/scripts/bootstrap.sh | sudo bash -s web
# already set up? just: sudo ~/pi-uploader/scripts/update.sh
```

nginx serves `/srv/web` (owned by your Pi user) on port 80, tailnet only. `scripts/web-hub.sh` (run by setup and update) deploys the hub:

| Path on the Pi | URL |
|---|---|
| `/srv/web/index.html` | `http://web/`: cyberpunk hub with live readout + hive-brain panel (replaces the old starter; a hand-made page is kept) |
| `/srv/web/dash/` | `http://web/dash/`: every Pi up/down, temp, disk, memory, units, lane logins, overseer targets |
| `/srv/web/queue/` | `http://web/queue/`: brain's jobs, with failures and filters (read-only) |
| `/srv/web/pulse/` | `http://web/pulse/`: fleet heartbeat, per-Pi vitals, uploads, and delegation savings. Add `?demo=1` for labelled sample data. Savings numbers wait on `GET /api/overseer/savings`. |
| `/srv/web/top-down-takeover/` | `http://web/top-down-takeover/demo/`: Top-Down Takeover, deployed by that repo's `tools/deploy-web.sh` (`/tdt/` redirects here) |
| `/srv/web/fast-n-furriest/` | `http://web/fast-n-furriest/`: Fast N Furriest, deployed by that repo |
| `/srv/web/games/<name>/index.html` | `http://web/games/<name>/` |
| `/srv/web/files/` | `http://web/files/` (directory listing) |
| — | `http://web/health` (for overseer) |

The hub-owned folders (`assets/ dash/ queue/ pulse/ hub/`) are replaced on every deploy; `games/`, `files/` and anything else you add are never touched.

**Dashboard data.** The browser only talks to web. nginx proxies fixed, GET-only paths (`/api/brain/health`, `/api/brain/jobs`, `/api/lane/<lane>/health`, `/api/overseer/health`, `/api/overseer/fleet`) over MagicDNS, so there's no CORS and no token in the browser or the repo.
Without tokens the hub still works from the `/health` endpoints (overseer's `/health` carries login status and per-host summaries). To unlock more, add any of these to `/etc/uploader.env` **on web**, then `sudo ~/pi-uploader/scripts/update.sh`:

| Line | Unlocks | Where to get it |
|---|---|---|
| `API_TOKEN=<brain's>` | upload queue (`/jobs`) | `sudo grep API_TOKEN /etc/uploader.env` on brain |
| `TASK_TOKEN=<overseer's>` | full fleet metrics (`/fleet`) | `sudo grep TASK_TOKEN /etc/uploader.env` on overseer |
| `HIVE_TOKEN=<GitHub fine-grained token>` | hive-brain panel (NOW.md active + Needs Brian, projects index), refreshed every 15 min | github.com → Settings → Developer settings → fine-grained token, repo `hive-brain` only, Contents: read-only. Or a read-only deploy key at `/etc/web-hub/hive_deploy_key` |
| `WEB_TAILNET=<tailnet>.ts.net` | only if auto-detect fails | Tailscale admin → DNS |

web-hub.sh writes them into root-only includes in `/etc/nginx/web-hub/`; the site only ever sees `hub/config.json` (which tokens exist, true/false).
Funnel requests (`Tailscale-Funnel-Request` header) get 403 on `/api/` and `/hub/`, so turning on Funnel never exposes the queue, fleet or hive panel.

Copy things over from any tailnet machine: `rsync -av mygame/ bemor@web:/srv/web/games/mygame/`.
Games get `Cross-Origin-Opener/Embedder-Policy` headers, so threaded Godot/Unity web exports work, and `.wasm` is served as `application/wasm`.
Top-Down Takeover and Fast N Furriest deploy themselves into `/srv/web/top-down-takeover/` and `/srv/web/fast-n-furriest/` from their own repos; web-hub.sh never touches those folders. `web/site/tdt/` is the old bundled demo and is no longer installed.
To share games publicly, enable HTTPS + Funnel for `web` in the Tailscale admin console and re-run with `FUNNEL=1`.
The address becomes `https://web.<tailnet>.ts.net/`, and the static site is then public, files included (the dashboard APIs stay tailnet-only).

## 5. Hardening (Phase 4)

web and overseer are Pi 5 4GB (see the table at the top). tiktok, insta, and clapper are Pi 4 4GB. The spare is a Pi 4.

Fleet SSH from overseer uses `~/.ssh/overseer_fleet` and OpenSSH on port 22. Re-run `~/pi-uploader/scripts/setup-fleet-ssh.sh` as `bemor` on overseer if a Pi is rebuilt. Leave Tailscale SSH enabled until this works for brain, tiktok, insta, clapper, and web:

```bash
ssh -i ~/.ssh/overseer_fleet -o BatchMode=yes -o ConnectTimeout=5 bemor@<tailscale-ip> true
```

If that command says Tailscale SSH requires an additional check, the Tailscale IP is still intercepted and sshd is not seeing the key. Do not run `tailscale set --ssh=false` until the command succeeds.

Once Tailscale SSH works from your phone, run `sudo ~/pi-uploader/scripts/harden-ssh.sh --tailscale` on each Pi.
It turns off password SSH and closes port 22 on the LAN, so the only way in is Tailscale SSH under your tailnet login.
If you'd rather use regular keys, put one in `~/.ssh/authorized_keys` and run it without `--tailscale`.
setup.sh adds 2 GB of swap on the browser lanes when the OS uses dphys-swapfile. Newer Pi OS uses zram instead.

## Check, update, recover

**Check everything** (from any Pi, or from your phone's SSH app):
```bash
~/pi-uploader/scripts/check.sh          # every Pi's health + the latest backup from each
sudo ~/pi-uploader/scripts/check.sh --deep   # also: are TikTok/Instagram still logged in, is the Pixel connected
```
It exits non-zero and prints FAIL lines when something's wrong. overseer also checks all of this every minute,
and sends an ntfy alert when a Pi goes down or a Pi's backup is more than 36 hours old.

**Update** (on each Pi, after changes are merged to `main`):
```bash
sudo ~/pi-uploader/scripts/update.sh
```
This pulls the code, installs any new Python dependencies, restarts the services, refreshes the backup timer, then runs `check.sh`.
It keeps `/etc/uploader.env`, browser logins and the Clapper calibration. Re-running the bootstrap line also works.
That path additionally upgrades the OS packages.

**Backups** run on their own: each Pi runs `pi-backup.timer` nightly around 03:30 and keeps its last 7 in `/var/backups/pi-stack/`.
It sends a copy to **overseer** with Taildrop. overseer files them under `/var/backups/pi-stack/<host>/` and keeps 14 per host.
overseer's own backups go to **brain**. Run one now with `sudo ~/pi-uploader/scripts/backup.sh`.

| Pi | What's backed up |
|---|---|
| all | `/etc/uploader.env` (tokens and settings) |
| brain | job queue database |
| tiktok, insta | browser profile, i.e. the platform login (caches skipped) |
| clapper | calibrated `clapper_flow.json`, the ADB key the Pixel trusts, the X browser profile |
| web | everything in `/srv/web` |
| overseer | its database, the Ollama service settings |

Taildrop must be allowed in the Tailscale admin console (it's on by default for personal tailnets), and all the Pis must be logged in as you.

**Recover a Pi** (dead SD card, corruption, or swapping hardware):
1. In the Tailscale admin console, **delete the old machine**. Otherwise the new one joins as `<host>-1`.
2. Flash Raspberry Pi OS Lite 64-bit with Raspberry Pi Imager: **same hostname**, user `bemor`, SSH on.
3. Run that Pi's bootstrap line (section 1). Any token it prints doesn't matter, because the restore puts the old ones back.
4. Fetch its backup from overseer (for overseer itself, use brain):
   ```bash
   # on overseer:
   ls /var/backups/pi-stack/<host>/
   sudo tailscale file cp /var/backups/pi-stack/<host>/<newest>.tgz <host>:
   # on the new Pi:
   sudo tailscale file get ~/
   sudo ~/pi-uploader/scripts/restore.sh ~/<host>-*.tgz
   ```
5. Run `~/pi-uploader/scripts/check.sh`. On clapper, accept the USB-debugging prompt on the Pixel if it asks again.
   If TikTok or Instagram show `logged_in: false`, log in again through `/login` (section 2).

If brain is restored, everything queued up to its last backup comes back. Jobs that were running are marked failed, so you can check them and use `/retry`.

## Operations

```bash
sudo systemctl status uploader-brain            # or uploader-lane@tiktok, overseer, nginx (web)
systemctl list-timers pi-backup                  # when the next backup runs
journalctl -u pi-backup -n 20                    # last backup's output
journalctl -u uploader-lane@insta -f             # live logs
ls ~/uploader-work/debug/                         # failure screenshots (browser + phone)
sudo nano /etc/uploader.env && sudo systemctl restart <unit>
```
Updating code: `git -C ~/pi-uploader pull && sudo ~/pi-uploader/scripts/update.sh` pulls the code and restarts the services.
On web it reloads nginx. It doesn't upgrade system packages, and it keeps `/etc/uploader.env` and the Pi's Clapper steps. Re-running the bootstrap line also works, and it does a full upgrade.

## Known limits
- TikTok and Instagram change their web UIs. When a step breaks, the failure screenshot shows which one.
  The selectors are near the top of each `lanes/*/app.py`.
- Clapper's confirmation step is optional until calibrated, so before then "done" means the Post button was tapped.
- The X lane posts text, up to 4 images plus text, a reply or a quote through x.com, and can read a post's views and replies (read-only). It does not post video. When X changes the composer, update the selectors in `lanes/x/x_flow.json`. The failure screenshot shows which step broke.
- Automated posting can trigger platform checks (captchas, "suspicious login"). Uploading at human-like rates helps.

## Support my work 🙏

I build pi-uploader and my other projects on my own, with spare time and old hardware. My biggest project, [DarkGarlic LLM](https://github.com/bemor187/garlic-llm/tree/darkgarlic) (a language model on a PS4's GPU), has a Stage 2 planned: bigger models across several PS4s. It is waiting on hardware I cannot afford yet. If this has been useful to you, anything helps, and I am truly grateful.

**Hardware I am hoping for (used is perfect):** PS4 Pros, Dell PowerEdge servers (or similar rack servers), GPU compute or cloud credits, a gigabit network switch.

**Money, any amount:**

- Cash App: [$bemor187](https://cash.app/$bemor187)
- PayPal: [kultivatedkustoms@gmail.com](https://www.paypal.com/donate/?business=kultivatedkustoms%40gmail.com&currency_code=USD)

To donate hardware or compute, [open an issue](https://github.com/bemor187/pi-uploader/issues/new). A ⭐ or a share helps too. Thank you.
