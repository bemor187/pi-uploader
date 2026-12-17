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
| clapper | Pi 4 4GB | ADB → X app on Pixel 3a | `uploader-lane-x` | 8101 |
| web | Pi 5 4GB | nginx static host: HTML games + files | `nginx` | 80 |
| overseer | Pi 5 4GB | AI tasker (Ollama router) + cluster monitor/alerts | `overseer`, `ollama` | 8200 (11434 localhost only) |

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
The session stays in the Pi's browser profile across reboots. Do the same at `http://insta:8100/login?...`.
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

### 3b. X lane (same Pixel, port 8101)

The X lane reuses the same phone. After updating the clapper Pi:

```bash
sed "s/__USER__/bemor/" /opt/uploader/systemd/uploader-lane-x.service | sudo tee /etc/systemd/system/uploader-lane-x.service
sudo systemctl daemon-reload
sudo systemctl enable --now uploader-lane-x
curl -H "Authorization: Bearer $LANE_TOKEN" http://clapper:8101/check
```

Calibrate the X screens the same way: `python -m lanes.x.dump_ui` and edit `lanes/x/x_flow.json`.
See `lanes/x/README.md` for full details and example `curl` commands (text, image, reply).

## 4. Submitting jobs (Grokbot / Claude Code)

```bash
curl -X POST http://brain/upload \
  -H "Authorization: Bearer $API_TOKEN" \
  -F "file=@clip.mp4" \
  -F "caption=New drop 🔥 #fyp" \
  -F "platform=tiktok,insta,clapper" \
  -F "callback_url=http://optional-webhook/endpoint"
# -> {"jobs":[{"job_id":"a1b2c3d4e5f6","platform":"tiktok"}, ...]}  (plus "job_id" when one platform)

# X examples (file optional for text-only; reply_to only for platform=x)
curl -X POST http://brain/upload -H "Authorization: Bearer $API_TOKEN" \
  -F "caption=Hello from the stack" -F "platform=x"
curl -X POST http://brain/upload -H "Authorization: Bearer $API_TOKEN" \
  -F "file=@photo.jpg" -F "caption=Nice shot" -F "platform=x"
curl -X POST http://brain/upload -H "Authorization: Bearer $API_TOKEN" \
  -F "caption=Agreed" -F "platform=x" -F "reply_to=https://x.com/user/status/123"

curl -H "Authorization: Bearer $API_TOKEN" http://brain/status/a1b2c3d4e5f6
# status: queued | running | done | failed, with detail

curl -H "Authorization: Bearer $API_TOKEN" http://brain/jobs
curl -X POST -H "Authorization: Bearer $API_TOKEN" http://brain/retry/a1b2c3d4e5f6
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
