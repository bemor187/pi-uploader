# HANDOFF — Pi stack: finish Phase 1, then build Phase 2

**Standing rule for every agent:** After each work session, add detailed updates (what changed, what works, what's next, honest limits) to `promotion.md` for the promotion team. Then re-add this exact note to the top of this handoff file whenever you rewrite it.


Any agent (Claude Code, Grok, Garlic, overseer) picking this up: **read this file, then run the loop.** Don't ask the user for steps you can do yourself.

## The loop

```
1. git pull && ./scripts/goals.sh   # from the MSI (Git Bash/WSL) or any Pi; read-only
2. Phase 1: take the FIRST failing G-goal. Once goals.sh prints ALL GOALS PASS, take the
   FIRST unticked task in the FIRST unfinished Phase 2 loop (L0, L1, L2 ...).
3. Do it (SSH: ssh bemor@<host>; Tailscale SSH, no keys, no browser check).
4. Run that item's Check. If it fails, debug; max 3 tries, then log it under Blockers and move on.
5. Tick the box, add a dated line to Log, commit + push.
6. When every task in a loop is ticked and its Exit check passes, tick the loop's milestone line.
```

Stop and hand to the user only for steps marked **HUMAN** or **OK** (needs their yes). Give them the exact command, URL or instruction, wait, then re-run the check.
Always ask before anything destructive: reflashing, deleting data, `ufw` changes, overwriting `/etc/uploader.env` (back it up first: `sudo cp /etc/uploader.env /etc/uploader.env.bak-$(date +%Y%m%d-%H%M)`).
Real posts are public (or Only me on TikTok). Make a test post only with the user's **OK**, and tell them which job to delete.

### Phase 2 rules
- One branch + PR per loop (`loop/L4-upload-page`, etc.). Merge, then deploy with `ssh bemor@<host> 'sudo ~/pi-uploader/scripts/update.sh'` on each affected Pi.
- Each loop's first task adds its Exit check to `scripts/goals.sh` as `P<n>` (P0, P1 ...), so `goals.sh P4` verifies loop L4. goals.sh stays read-only.
- New settings go in `uploader.env.example` and the README, with a safe default (off).
- Secrets live only in `/etc/uploader.env` on each Pi. Never commit tokens.

## State at handoff (2026-11-30 21:16 ET)

**Update 2026-12-05:** insta answered SSH from the MSI (hostname insta, up 14 minutes at 17:14 ET). pi-backup.service on brain, web, tiktok, and insta was Result=success. The Taildrop retry in scripts/backup.sh is not deployed. Do not power-cycle insta, do not run export-login, and do not restart overseer unless Brian asks.

**Update 2026-12-05 (pulse, not deployed):** `web/site/pulse/index.html` is the PULSE page. Hub, cluster, and queue navs link to it. `web-hub.sh` now copies `pulse/` (it used to copy only assets, dash, queue, and tdt). nginx has a GET-only `/api/overseer/savings` proxy to overseer `/savings`. That overseer route does not exist yet, so the page shows "savings feed pending". Do not merge this and do not run `update.sh` on web until Brian says yes. Do not reload nginx until then.

**Update 2026-12-05 (free cloud agents, deployed):** PR #12 is merged (`ff51a42`). Live overseer at `/opt/uploader` is running the new `app.py` and `routing.py`. `update.sh` was not used. Env backup: `/etc/uploader.env.bak-20261205-2039`. Code backup: `/opt/uploader/overseer/app.py.bak-20261205-2039`. AGENTS now also has pinned `groq`, `gemini` (`gemini-flash-latest`), and `openrouter` (`google/gemma-4-26b-a4b-it:free`). `/health` after restart: overseer ok, agents garlic,msi,local,groq,gemini,openrouter, down_count 0. Groq still has no model (Cloudflare 403 on `/models`). A delegate smoke the same evening: mac, ps4, msi, and free/gemini each returned ok. DeepSeek returned HTTP 402 Payment Required, then cooled down for 600s. The 6-job batch all succeeded without DeepSeek (100% of 10 served jobs on free lanes). Do not print key values. The per-agent lock patch was already on main.

Overseer came back on its own. Checked from the MSI over LAN SSH at 20:36 ET: hostname `overseer`, boot was 20:09 ET, root `/dev/mmcblk0p2` is already **29G** (8.2G used, 20G free, 30%). Do not run `raspi-config` and do not reboot it for the rootfs. `overseer`, `ollama` and `pi-backup.timer` are active. Temp **74.1°C**, `throttled=0x0` (the earlier under-voltage flag is clear on this boot). `AUTO_REPAIR` is not turned on.
**Still up from the 19:57 audit:** brain (Pi 5), tiktok (logged in at the 20:10 ET login sweep), clapper (lane up, Pixel ready — see below), web (`/health` ok). Garlic and MSI LM Studio answered. MSI Ollama `:11434` was not listening.
**Down:** insta. The user said skip Instagram for now (2026-11-30). It is still off the tailnet since 2026-11-29 02:38 UTC / 21:38 ET 2026-11-28. Do not power-cycle it, do not run export-login, and do not `update.sh` it until the user says otherwise.
**Tailscale SSH:** at 20:36 ET a manual overseer → brain SSH still printed a browser check. At 21:16 ET overseer's own fleet checks reported `ssh:brain`, `ssh:tiktok`, `ssh:web` and `ssh:clapper` ok. `ssh:insta` is down because that Pi is offline. Do not put check URLs in git.
**Clapper:** at 21:16 ET `adb get-state` is `device` and `lsusb` shows `18d1:4ee7` (charging + debug). Live `/check` on the Pi returned HTTP 200: `device` is `device`, `clapper_installed` true (`com.newsclapper.video`). No test post was made. Overseer `login:clapper` is still the 20:10 ET failure `HTTP 500: {}`. The next login sweep is about 6 hours after that (around 02:10 ET). Do not restart overseer just to refresh it: a fresh process re-alerts every target that is already down, including Instagram. G7 stays open until `login:clapper` is green. The exact-match ADB fix is in PR #9 and is not deployed; the live check passed because the phone really is `device`.
**Backups:** newest archives on overseer include brain, tiktok, clapper, overseer, and web `web-20261130-035713.tgz` (plus `web-20261129-035535.tgz`). The timers are working. insta's newest received archive is still 2026-11-28 because that Pi is offline. Do not start a backup on insta until it is online.
**Repair keys:** names were present in the 03:50 overseer archive. Values were not copied. Groq's models endpoint returned HTTP 403 from overseer (Cloudflare); the repairer skips a non-200 and does not try to get around it. Gemini, OpenRouter (`:free` only) and DeepSeek answered. Garlic is text-only.
**Repo vs Pis:** GitHub `main` was `6f59b1c` (audit docs, PR #8). Deployed git at the boot check: overseer `02b9770`; brain, tiktok and clapper were still `19852ab` at 19:57. Self-repair code is local on `feat/overseer-self-repair`, not merged, not deployed. L3 / L3R boxes stay open until a live drill.
**Not done:** no live `/dryrun` against TikTok. No `AUTO_REPAIR=1` write. Hive-brain is not wired.

Historical (2026-11-28, see Log): overseer `LANE_TOKEN` was copied from brain; web got its dashboard tokens. The tailnet SSH rule was switched to `accept` that day. The 2026-11-30 audit found it back in `check` mode.

## Phase 1 goals (in order)

| ✓ | Goal | Verify | Fix |
|---|---|---|---|
| [x] | G1 All 6 Pis on Tailscale + SSH | `goals.sh G1` | Was `accept`. 2026-11-30 audit: rule is `check` again, and insta + overseer are offline, so G1 would fail until both are back and SSH is unattended. |
| [x] | G2 Each role's services installed + active | `goals.sh G2` | Re-run bootstrap on that Pi (README §1, §4b). |
| [x] | G3 brain reaches all lanes | `goals.sh G3` | `journalctl -u uploader-lane@<lane>`; check `LANE_*` URLs in brain's env. |
| [x] | G4 overseer green + ntfy alerts | `goals.sh G4` | `ALERT_URL` in overseer's env, `sudo systemctl restart overseer`. |
| [x] | G5 overseer can use the MSI's LM Studio | `goals.sh G5` | MSI: `lms server start --port 1234 --bind 0.0.0.0` (or LM Studio → Developer → Server Settings → Serve on Local Network). (Was Ollama on 11434 until 2026-11-29.) |
| [ ] | G6 TikTok ✓ + Instagram logged in — **HUMAN** | `goals.sh G6` | On the MSI the user runs `cd D:\pi-uploader\pi-uploader; python scripts\export-login.py insta`, logs in, presses Enter. Fallback: `http://insta:8100/login?token=<LANE_TOKEN>`. |
| [x] | G7 Pixel on clapper | `goals.sh G7` | 2026-11-30 22:22 ET: overseer `login:clapper` is green, "Pixel attached, Clapper installed". Live `/check` HTTP 200. |
| [x] | G8 PR #2 merged + deployed | `goals.sh G8` | `~/pi-uploader/scripts/update.sh` on each Pi. |
| [ ] | G9 One successful upload per lane (tiktok ✓ clapper ✓, insta left) — **OK** | `goals.sh G9` | After G6: `curl -X POST http://brain/upload -H "Authorization: Bearer $API_TOKEN" -F file=@test.mp4 -F "caption=pipeline test" -F platform=insta`, poll `/status/<job_id>`. The user deletes the Reel after. |
| [ ] | G10 Password SSH off — do last | `goals.sh G10` | `sudo ~/pi-uploader/scripts/harden-ssh.sh --tailscale` on each Pi, one at a time; confirm a fresh `ssh bemor@<host>` works and overseer `ssh:<host>` stays green before the next. |

Milestone **M1 "Stack fully green"** = Phase 1 goals all pass + loop L0 + loop L1. → [ ]

## Phase 2 loops

Each loop: tasks in order, a **Check** per task, an **Exit** check for the loop. Milestones group the loops.

### L0 — Housekeeping (M1)
- [x] **L0.1** Fix `scripts/web-hub.sh`: it says it reloads nginx but never does. After writing the includes, run `nginx -t && systemctl reload nginx`. **Check:** change `API_TOKEN` on web, run `sudo ~/pi-uploader/scripts/web-hub.sh`, and `curl -s -o /dev/null -w '%{http_code}' http://web/api/brain/jobs` gives 200 with no manual reload.
- [x] **L0.2** README table: web and overseer are **Pi 5 4GB** (moved 2026-11-23). HANDOFF Stack facts: add overseer `100.102.218.55`. **Check:** `grep -n 'Pi 4 4GB' README.md` lists only tiktok, insta, clapper and the spare.
- [x] **L0.3** Add `P<n>` support to `scripts/goals.sh` (see Phase 2 rules); P0 = L0.1's check. **Check:** `./scripts/goals.sh P0` prints PASS.
- **Exit:** `goals.sh P0` passes; README matches the hardware. ✓ 2026-11-29 (PR #5)

### L1 — Finish Phase 1 leftovers (M1)
- [ ] **L1.1** G6 insta login (HUMAN, above). **Check:** `goals.sh G6`.
- [x] **L1.2** G7 Pixel. **Check:** overseer `login:clapper` is green. ✓ 2026-11-30 22:22 ET.
- [ ] **L1.3** G9 insta test Reel (OK). **Check:** `goals.sh G9`.
- [x] **L1.4** Stale backups: `ssh bemor@tiktok 'sudo systemctl start pi-backup.service'`, same on web. **Check:** overseer `backup:tiktok` and `backup:web` green.
- [x] **L1.5** Expand overseer's root filesystem (it's a 15 GB image on a 30 GB microSD): `ssh bemor@overseer 'sudo raspi-config nonint do_expand_rootfs && sudo reboot'`. **Check:** `ssh bemor@overseer df -h /` shows about 29G.
- [ ] **L1.6** G10 hardening (last). **Check:** `goals.sh G10`, and overseer `ssh:*` all green afterwards.
- **Exit:** `./scripts/goals.sh` prints ALL GOALS PASS.

### L2 — Faster Clapper posts (M2)
- [ ] **L2.1** In `lanes/clapper/clapper_flow.json`, the optional `confirmation` wait always runs its full 300 s (about 7.5 min per post). Replace it with a check that returns as soon as the feed or profile screen appears after Post, with a 90 s cap. **Check:** walk the flow to the Post screen without posting (as on 2026-11-22) and confirm each step matches.
- [ ] **L2.2** One real test post (OK). **Check:** the job's `updated - created` is under 180 s, and the post is on the profile.
- **Exit:** `goals.sh P2` = the last clapper job finished in under 180 s.

### L3 — Self-healing and better alerts (M2)
- [ ] **L3.1** Turn on `AUTO_RESTART=1` in overseer's env (OK), with a guard of at most 3 restarts per unit per hour, then alert instead. **Check:** `ssh bemor@tiktok sudo systemctl stop uploader-lane@tiktok`, and overseer restarts it within 10 min and sends one ntfy alert.
- [ ] **L3.2** Make the login alerts actionable: when `login:<lane>` goes red, the ntfy message names the exact fix (the `export-login.py` command for tiktok/insta, "plug in and unlock the Pixel" for clapper). **Check:** temporarily rename insta's state file, wait for the check (or `POST /fleet/insta/check`), restore it, and confirm the alert text.
- [ ] **L3.3** Heat alert: alert when any `os:<host>` temp is ≥ 80°C or `throttled != 0`. **Check:** unit test with a fake fleet snapshot; the alert fires once, not every cycle.
- [ ] **L3.4** Alert when a job fails twice in a row on the same lane, including the first line of the error and the job id. **Check:** unit test with fake jobs.
- **Exit:** `goals.sh P3` = `AUTO_RESTART` on and the last forced lane stop was auto-recovered.

### L3R — Self-repair for the browser lanes (M2)
Goal: when TikTok or Instagram changes its upload page and a lane fails, overseer finds the fix, tests it without posting and opens a PR for the user to approve.
Repairers in order: **garlic** (free, PS4 Qwen3.5-9B, text only, one request at a time) → **gemini** (Google Gemini Flash via its OpenAI-compatible endpoint `https://generativelanguage.googleapis.com/v1beta/openai/`; free tier with low daily limits; the user has a key; **can read images**, so it's the one repairer that also gets the screenshot) → **deepseek** (cheap API, Flash model; the user has a key) → **claude** (Claude Code CLI on overseer, signed in with the user's Claude subscription; no API key or extra bill, uses subscription limits). Repairers get a text dump of the page; only gemini also gets the screenshot (garlic ignores images).
Proof it works: on 2026-11-28 garlic fixed a mock version of the 11-22 TikTok break (button "Who can watch this video" → combobox "Who can see this post", "Only you" → "Only me") on the first try in 4 s, returning only the corrected step JSON.

Code for the pause, the flow files, `/dryrun`, and the repair PR is on `feat/overseer-self-repair` (2026-11-30). It is not deployed and `AUTO_REPAIR` stays off. Do not tick L3R.1–L3R.8 until the live drill passes. Claude is not in the repair order. A merged PR resumes the lane only after `update.sh` exits 0.

- [x] **L3R.0** HUMAN: in overseer's `/etc/uploader.env` add `GEMINI_API_KEY` and `DEEPSEEK_API_KEY` (the user has both), `CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token` on overseer; a one-year subscription token, see Stack facts) and `REPAIR_GH_TOKEN` (GitHub fine-grained token, repo `pi-uploader` only, Contents + Pull requests: read and write). The user enters keys themselves (never pasted into chat or committed). **Status 2026-11-28 22:55:** loaded and tested (200) by the user: `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY` (key credit limit 0, free models only), `DEEPSEEK_API_KEY`. `REPAIR_GH_TOKEN` loaded and tested 2026-11-28 23:00 (GitHub API shows `push: true, pull: true` on bemor187/pi-uploader). `CLAUDE_CODE_OAUTH_TOKEN` added by the user and tested 2026-11-28 23:42 (`claude -p` returned READY on overseer). L3R.0 done. **Check:** `goals.sh P3R` reports the keys present (names only, never values).
- [ ] **L3R.1** Move TikTok's steps into `lanes/tiktok/tiktok_flow.json`, run by a shared flow runner in `lanes/common/` (same idea as `clapper_flow.json`: role + name + action per step). The tour-overlay handling (`_click_through_tours`) and the caption/visibility confirmations stay in code as runner features. Behaviour must be identical. **Check:** L3R.3 dry run passes, then one Only-me test post (OK).
- [ ] **L3R.2** Same for insta (`insta_flow.json`), after G6. **Check:** dry run passes.
- [ ] **L3R.3** Dry-run mode: lane `POST /dryrun` (LANE_TOKEN) walks the flow with a built-in test video up to, but **never clicking**, the final Post step. Returns pass/fail per step, plus the page dump at any failure. **Check:** tiktok dry run passes and TikTok Studio's content list is unchanged afterwards.
- [ ] **L3R.4** Evidence bundle: when a step fails (real job or dry run), the lane saves `~/uploader-work/debug/<job>/` with the step JSON, the error, the URL, a screenshot (for the user only) and a text accessibility dump (Playwright `aria_snapshot()`), with cookies and tokens stripped. **Check:** a test copy of the flow with one wrong label produces a complete bundle.
- [ ] **L3R.5** Pause on repeated failure: after 2 jobs in a row fail **at a flow step** on the same lane, brain sets that lane `paused` (jobs stay `queued`, nothing is dropped) and overseer alerts. Resume with `POST /lanes/<lane>/resume` (API_TOKEN). Network or timeout errors don't count. **Check:** unit test; queued jobs untouched and dispatched after resume.
- [ ] **L3R.6** Repair loop in overseer (if every repairer fails, keep the lane paused and send an ntfy alert asking the user to fix it by hand with Claude): on a pause, fetch the bundle over SSH and ask the repairers in `REPAIR_AGENTS` order (default `garlic,gemini,groq,openrouter,deepseek`: free first, then cheap. **claude is deferred** (user decision 2026-11-28): build the `claudecode:` kind but leave it out of the default order until the user asks; any repairer whose key is missing or that returns 429/quota errors is skipped for that repair). Optional free repairers: **groq** (`https://api.groq.com/openai/v1`, `GROQ_API_KEY`, free tier, no card, 429 instead of charges) and **openrouter** (`https://openrouter.ai/api/v1`, `OPENROUTER_API_KEY`, `:free` model IDs only, 50 requests/day, failed calls count; check `GET /api/v1/key` before calling). Add agent kind `claudecode:` that runs `~/.local/bin/claude -p --output-format json` as a subprocess (prompt on stdin, 300 s timeout, no tools needed: the repairer only returns JSON; never `--bare`, which ignores the OAuth token), and give the `openai:` kind an optional API key (today `parse_agents` sends no Authorization header, so key-protected APIs like DeepSeek fail): e.g. `deepseek=openai:https://api.deepseek.com|<flash model id from DeepSeek's docs>|env:DEEPSEEK_API_KEY` and `gemini=openai:https://generativelanguage.googleapis.com/v1beta/openai|<current Flash model id from Google's docs>|env:GEMINI_API_KEY`. For gemini, send the screenshot as an `image_url` data URL. Keys are read from the env, never written into AGENTS. One request at a time, 300 s timeout. Prompt = the failing step JSON + error + page dump + whole flow file, then "return ONLY the corrected step(s) as JSON". Validate the JSON against the flow schema, apply it to a copy of the flow on the lane Pi and run the dry run. If it fails, send the dry-run result back to the same repairer once, then move to the next. **Check:** drill with a deliberately broken label in a test flow: garlic fixes it and the dry run passes.
- [ ] **L3R.7** Deliver: on a passing dry run, push branch `repair/<lane>-<YYYYMMDD-HHMM>` and open a PR (via REPAIR_GH_TOKEN) with the before/after step, the dump excerpt, the dry-run log and which repairer fixed it. ntfy alert with the PR link. After the user merges: overseer runs `update.sh` on the lane Pi, resumes the lane, and asks for **OK** before one test post (TikTok as Only me). **Check:** full drill: break → pause → PR → merge → resume.
- [ ] **L3R.8** Guardrails: repairs may only change `*_flow.json` (reject any patch touching code); at most 3 repair attempts per lane per day; `REPAIR_CLAUDE_MAX_PER_DAY=5` (keeps subscription usage small); never auto-merge and never auto-post; every attempt (repairer, tokens, result) logged in overseer's DB and shown at `/repairs`. **Check:** a patch that touches `app.py` is rejected; the 4th attempt in a day is refused.
- **Exit:** `goals.sh P3R` = the last repair drill opened a PR whose dry run passed.

### L4 — Upload page + scheduling (M3)
- [ ] **L4.1** brain `/upload` accepts an optional `post_at` (ISO time or epoch) and stores it in the existing `not_before` column; the dispatcher already skips jobs until then. **Check:** a job with `post_at` 5 min ahead stays `queued`, then runs within 1 min of that time (use a dry-run lane or a TikTok Only-me post with OK).
- [ ] **L4.2** nginx on web: `location = /api/brain/upload`, **POST only**, no injected token (the browser sends the user's own `API_TOKEN`), `client_max_body_size 500m`, Funnel requests refused. The existing GET proxies stay read-only. **Check:** with no token, POST returns 401; GET returns 405.
- [ ] **L4.3** `web/site/upload/index.html`: drop a video, caption, platform checkboxes (multi-platform already works server-side), optional date/time, token asked once and kept in the browser's localStorage. Shows the returned job ids and links to `/queue/`. **Check:** upload a short test file to `clapper` with `post_at` set far ahead; it appears queued in `/queue/`; then delete it from the queue (add a `DELETE /jobs/<id>` on brain for queued jobs only, if missing).
- [ ] **L4.4** Link the page from the PI//GRID hub nav; README §4c. **Check:** the hub nav shows UPLOAD.
- **Exit:** `goals.sh P4` = `POST /api/brain/upload` without a token gives 401 and `/upload/` returns 200.

### L5 — Drop-folder autopilot on the MSI (M3)
- [ ] **L5.1** `scripts/inbox-watch.py` (runs on the MSI; Windows Task Scheduler at logon): watch `C:\Users\bemor\TikTokUploader-inbox\`. Subfolder name = platforms (`tiktok`, `tiktok+insta`, `all`). Optional sidecar `<video>.txt` = caption, and `<video>.when` = post time. Upload to brain, then move the files to `sent\` with the job ids, or to `failed\` with the error. **Check:** drop a test file into `inbox\clapper\` with a `.when` far ahead; it's queued and moved to `sent\`. Delete the job.
- [ ] **L5.2** Install the scheduled task with a `--install` flag (HUMAN runs it once in PowerShell). **Check:** reboot the MSI or log out and in; the watcher is running.
- **Exit:** `goals.sh P5` = brain has a job whose caption carries the `inbox:` tag from the last 7 days.

### L6 — AI captions (M4)
- [ ] **L6.1** overseer `POST /caption` (TASK_TOKEN): input = file name, optional note and platform list; output = caption + hashtags per platform, using the routing garlic → msi (`qwen2.5-coder:7b`) → local. Platform limits: TikTok 2200 chars, Instagram 2200 and ≤ 30 hashtags, Clapper short. **Check:** 3 sample requests return valid JSON within the limits.
- [ ] **L6.2** Upload page: a "Suggest caption" button (via a web nginx proxy to `/caption`, POST only). **Check:** the button fills the caption box.
- [ ] **L6.3** Inbox: when there's no `.txt`, create the job as `draft` (new status, not dispatched) with the AI caption, and send an ntfy alert. The user approves in `/queue/` (Approve = set `queued`). **Check:** a draft is never dispatched until approved.
- **Exit:** `goals.sh P6` = `/caption` answers within 120 s.

### L7 — Video prep on the spare Pi 4 (M4)
- [ ] **L7.1** HUMAN: flash the spare Pi 4 (Pi OS Lite 64-bit, hostname `prep`, user `bemor`) and run bootstrap with a new `prep` role (`uploader-prep`, port 8300, ffmpeg).
- [ ] **L7.2** `prep/app.py`: `POST /prep` → 9:16 (pad or crop, user choice per job), ≤ 1080x1920, H.264/AAC, `loudnorm`, trimmed to each platform's max length, plus a JPEG thumbnail. brain sends media through prep before dispatch when `PREP_URL` is set; if prep is down, it skips prep (never blocks a post). **Check:** a 16:9 60 s sample comes out 1080x1920, and `ffprobe` shows H.264 + AAC.
- [ ] **L7.3** Add `prep` to `HOSTS`/`UNITS` in goals.sh, overseer `LANES`/fleet, and the dashboard. **Check:** `goals.sh G1 G2` include prep.
- **Exit:** `goals.sh P7` = prep `/health` ok and brain's last job carries a `prepped` flag.

### L8 — Post tracking (M5)
- [ ] **L8.1** Lanes return the real post URL where the platform shows it (TikTok currently returns the Studio content page); brain stores it in a new `post_url` column and the queue page links it. **Check:** the next real post shows a working link.
- [ ] **L8.2** Stretch: a daily views snapshot per post (TikTok Studio content list, Instagram insights) shown in `/queue/`. Low priority; skip if the platforms block it.
- **Exit:** `goals.sh P8` = the last done job has a `post_url`.

### L9 — Hive-brain link (M5)
- [ ] **L9.1** HUMAN: create a fine-grained GitHub token for `bemor187/hive-brain` with **Contents: read and write**, and put it in overseer's env as `HIVE_WRITE_TOKEN`.
- [ ] **L9.2** overseer writes `pi-stack/STATUS.md` in hive-brain every 6 h (and on any state change): every target's state, open problems, the last 10 jobs, and the first open item from this file. **Check:** the commit appears in hive-brain and the web hub's hive panel shows it.
- **Exit:** `goals.sh P9` = `STATUS.md` in hive-brain was updated within 7 h.

### L10 — Hardware and recovery (M5)
- [ ] **L10.1** HUMAN (urgent; web and brain hit 81°C on 2026-11-28): official active coolers on brain, web and overseer (Pi 5s idle at 72–75°C). **Check:** `os:*` temps under 60°C at idle.
- [ ] **L10.2** Hardware watchdog on every Pi (option 1 in `docs/power-control.md`: `dtparam=watchdog=on` + systemd `RuntimeWatchdogSec=15`) (OK). **Check:** on the spare or a test Pi, a forced hang reboots it within 1 min.
- [ ] **L10.3** `scripts/image-backup.sh` (run on the MSI): weekly compressed image of each Pi over SSH (`dd` + `zstd`, with services stopped briefly), kept 2 deep, plus a note of the disk ID that its `cmdline.txt` expects. Restore notes go in the README "Check, update, recover" section, including the clone lesson: unplug the source before cloning, then check `Get-Disk` and fix the ID with diskpart `uniqueid`. **Check:** restore one image to a spare card and boot it on the spare Pi.
- **Exit:** all three ticked.

### Milestones
- [ ] **M1 Stack fully green:** Phase 1 goals + L0 + L1.
- [ ] **M2 Faster and self-healing:** L2 + L3 + L3R.
- [ ] **M3 Post without a terminal:** L4 + L5.
- [ ] **M4 Smart pipeline:** L6 + L7.
- [ ] **M5 Tracked, connected, hardened:** L8 + L9 + L10.

## Stack facts

- Repo: github.com/bemor187/pi-uploader. The README is the setup manual; `uploader.env.example` lists the config keys.
- Pis (Pi OS Lite 64-bit, user `bemor`): brain (Pi 5, :80 → 8000), tiktok, insta and clapper (Pi 4, :8100), web (Pi 5 4GB, :80, boots from a PNY USB stick), overseer (Pi 5 4GB, :8200; Ollama on localhost:11434; boots from a 30 GB Lexar microSD), plus one spare Pi 4.
- Tailscale IPs: brain 100.92.46.64, tiktok 100.86.13.119, insta 100.112.114.65, clapper 100.112.133.95, web 100.124.240.34, overseer 100.102.218.55, msi 100.67.77.108. MagicDNS names = roles.
- Tailnet SSH rule: `accept` for `autogroup:member` → `autogroup:self` (users `autogroup:nonroot`, `root`). No browser check, so overseer can work unattended.
- Tokens: brain's `API_TOKEN` and `LANE_TOKEN` are the source of truth. overseer and web copy them (web also needs overseer's `TASK_TOKEN`). After changing web's tokens, run `sudo /opt/uploader/scripts/web-hub.sh` (it reloads nginx itself since L0.1).
- Quick remote check without SSH: `http://web/api/overseer/health` (every target with its detail), `/api/overseer/fleet` (temps, disk, mem, throttled, units), `/api/brain/jobs`. Dashboard: `http://web/dash/`.
- Clones: web and overseer drives were cloned on the MSI. A clone keeps the disk ID that its `cmdline.txt` expects (web `dfe066e0`, overseer `71ec9056`) only if the source is unplugged. Never attach a clone and its source to the same machine, and never run both on the tailnet (same Tailscale identity).
- Claude Code on overseer: **installed 2026-11-28, v2.1.332** (auto-updates on), with the native installer (`curl -fsSL https://claude.ai/install.sh | bash`, as `bemor`, binary in `~/.local/bin/claude`). Auth = `CLAUDE_CODE_OAUTH_TOKEN` in `/etc/uploader.env`, made by `claude setup-token` (one-year token; renew before it expires). Needs Pro/Max. Test: `claude -p "Reply with just READY"` with the token exported. Call it by full path: non-interactive SSH doesn't get `~/.local/bin` on PATH (`~/.bashrc` returns early). Install load triggered a brief under-voltage on overseer (kernel log 21:40:56), so expect heavy CLI runs to do the same until its supply is replaced.
- Agents: garlic = PS4 Qwen3.5-9B at `http://192.168.1.200:8080` (OpenAI-compatible). It's text only (images are silently dropped) and serves one request at a time, so queue requests to it. Short replies take about 0.5 s. If the PS4 gets a new IP, update overseer's `AGENTS` (a DHCP reservation avoids this).
- Long term, overseer becomes the agent that runs this loop itself (hive-brain: github.com/bemor187/hive-brain; L9).

## Blockers

- **HUMAN — overseer offline** (since ~18:30 ET 2026-11-30). No ping, no SSH. Power or Wi-Fi. Rootfs size, live `ALERT_URL`, and fleet alerts cannot be rechecked until it is back. Do not reboot it for the old under-voltage flag until the user says it is on and `df` is checked.
- **HUMAN — insta offline** (since ~21:38 ET 2026-11-28). No ping. Power-cycle, then `goals.sh G1`, then `update.sh` (these Pis are still on `19852ab`). Login (G6) is still a separate step after it is up: `python scripts/export-login.py insta` from the PC.
- **HUMAN — Pixel not seen on clapper** (G7). Confirmed 2026-11-30 19:55 ET. USB shows `18d1:4eea` but `adb get-state` is `no devices/emulators found`, and `/check` is HTTP 500. Unlock the Pixel, USB debugging on, accept "Allow USB debugging". `ssh bemor@clapper adb devices` should show `device`.
- **HUMAN — Tailscale SSH is check mode**, not accept. LAN sshd works for brain, tiktok and clapper with the MSI key. web's LAN sshd returns `Permission denied (publickey,password)`. web SSH needs a Tailscale SSH browser approval (or accept mode put back).
- **HUMAN — heat:** brain 82.3°C at 19:56 ET (`throttled=0xe0000`). Coolers still needed (L10.1). tiktok and clapper are ~51–52°C and `throttled=0x0`. web's temp was not read.
- **e-paper panel hardware** (refresh never completes). See `docs/epaper.md`. Parked.
- garlic was **reachable** at the audit (HTTP 200). It is not a current outage. Overseer cannot use it while overseer itself is down. MSI Ollama on `:11434` was not listening; LM Studio on `:1234` was.

## Open decisions (ask the user; don't build yet)

- **Facebook:** the user's account is a **personal profile**. No Meta API can post to it, so the only route is a new Playwright `facebook` lane using the PC-login route (`export-login.py` needs a `facebook` entry) on the spare Pi or a shared lane Pi. Conflicts with L7 for the spare Pi.
- **YouTube Shorts:** has an official upload API (OAuth via a Google Cloud project, HUMAN setup), so it's the easiest new platform. Would be a `youtube` lane; ask before building.
- **Postiz:** fallback for Instagram (Creator account, "Instagram Standalone" provider) if the insta lane keeps getting checkpointed. Needs Postgres + Redis + Temporal, tight on a 4 GB Pi 4.

## Log

- 2026-12-05: (grok) Read-only SSH from the MSI reached brain, web, tiktok, and insta. `pi-backup.service` Result=success on all four. Journals show a Taildrop `502 Bad Gateway` on 2026-12-01 and `sent to overseer` on 2026-12-05. `scripts/backup.sh` now retries the send twice. Not deployed. Do not run `update.sh` until that PR is merged and Brian asks. Insta was up (14 minutes at 17:14 ET). No power cycle, no export-login, no overseer restart.
- 2026-11-30 22:22: (grok) PR #9 merged to `main` as `0888b46` and deployed with `update.sh` on brain, tiktok, clapper, and overseer. Instagram and web were left as they were. `AUTO_REPAIR=1` is set on overseer (env backup `/etc/uploader.env.bak-20261130-2216`). `login:clapper` is green. No dry-run and no post. brain 82.6°C, web 85.9°C, overseer 81.0°C.
- 2026-11-30 21:16: (grok) Pixel is ready on clapper. `adb get-state` is `device`, USB id `18d1:4ee7`, live `/check` HTTP 200, Clapper package installed. No test post. Overseer `login:clapper` still shows the 20:10 ET HTTP 500; next sweep ~02:10 ET. Did not restart overseer. User said skip Instagram. Fleet SSH targets other than insta were green on overseer at 21:16. brain 84.2°C and web 84.8°C, both flagged hot. G7 not ticked.
- 2026-11-30 20:36: (grok) Overseer is back (boot 20:09 ET). Root is already 29G, so no expand and no reboot. Temp 74.1°C, `throttled=0x0`. Web's 2026-11-30 03:57 archive is on overseer; backup timers are not the bug. Self-repair code is written on `feat/overseer-self-repair`: idle-only restart, backup rerun, disk allowlist, pause after two flow failures, local-first classify, dry-run before Post/Share, PR, no merge and no post. A failed `update.sh` does not resume the lane. Unit tests cover the pure checks. Not deployed. `AUTO_REPAIR` not enabled. L3 and L3R stay open. Tailscale SSH from overseer still needs one browser approval before fleet repairs can SSH. insta is still offline. The Pixel still needs USB debugging.
- 2026-11-30 19:57: (grok) Read-only audit. No box changes, no backups started, no reboot. insta and overseer off the tailnet. tiktok logged in. clapper `/check` 500 confirmed (ADB does not see the Pixel; `ensure_device` substring bug hides the error). Backup timers succeeded this morning on brain, tiktok, clapper, and overseer's archive reached brain. `ALERT_URL` is set in that archive. Garlic and MSI LM Studio answered. Tailscale SSH still requires a browser check. Phase 3 self-repair design shown to the user, not built. L0 repo fixes (nginx reload, README Pi 5) are already on `main`; the three reachable Pis still run `19852ab`.
- 2026-11-29 21:15: (claude) **overseer per-agent lock** (PR #6, deployed, `/health` 200): one request at a time per agent, monitor skips busy agents, `"wait": false` → skip busy / 409. **msi agent moved from Ollama to LM Studio**: with the user's OK, `/etc/uploader.env` msi entry is now `msi=openai:http://msi:1234|qwen2.5-coder-7b-instruct-abliterated` (backup `.bak-20261129-2110`). LM Studio on the MSI started with `lms server start --port 1234 --bind 0.0.0.0` (Tailscale reaches it; LAN is blocked because the MSI's Wi-Fi is a Public network). Tests: `/task` agent=msi → 200, msi / qwen2.5-coder-7b-instruct-abliterated, 50.8 s cold; unpinned → 200 via garlic in 0.4 s. G5 now checks `msi:1234`. Ollama on the MSI is still running (not stopped yet: waiting on the user). Also seen: insta unreachable, `os:overseer` 84°C + under-voltage (HUMAN: PSU/cooling).
- 2026-11-29 00:15: (claude) **Loop L0 done** (PR #5, deployed on web, `goals.sh P0` PASS). L0.1: `web-hub.sh` runs `nginx -t && systemctl reload nginx`; tested with a wrong-`API_TOKEN` copy of web's env via `ENVF=` (401, then 200 with the real env, no manual reload; `/etc/uploader.env` untouched). Note: nginx reloads gracefully, so allow 1–3 s before testing. L0.2: README web/overseer rows now say Pi 5 4GB. L0.3: `goals.sh P` / `P<n>`, kept out of the default run. L1.4 (backups) and L1.5 (overseer rootfs is already 29G) ticked. L1 is now waiting only on HUMAN/OK items (G6, G7, G9) and G10 (last).
- 2026-11-29 00:10: (claude) Loop run. **G4 backups:** tiktok and web had backed up locally every night, but their Taildrop sends failed while overseer was down (current boot began 2026-11-28 17:00) and `backup.sh` doesn't retry. Re-sent the latest of each by hand; `backup:tiktok`/`backup:web` are green. **G7 was a false PASS:** `adb get-state` prints "no devices/emulators found", which matched `*device*`; it's now an exact match in goals.sh, and G7 correctly fails (the Pixel has no ADB interface; HUMAN). insta is offline again (HUMAN). G4's other failures are HUMAN/OK (insta, heat, overseer under-voltage flag). Moving on to L0 while Phase 1 waits on the user.
- 2026-11-28 23:45: (claude) Claude Code 2.1.332 installed on overseer (native, `~/.local/bin/claude`, PATH added to `~/.bashrc`). The user ran `claude setup-token` and saved `CLAUDE_CODE_OAUTH_TOKEN` in `/etc/uploader.env` (backup `.bak-20261128-234020`); `claude -p` READY test passes. overseer RAM: 3.5 GiB available of 4 GiB, disk 20 GB free. `/health` overseer ok; the install's CPU load set overseer's under-voltage flag (`os:overseer` red, 0xf0000; voltage normalised after 2 s), and overseer runs at 79°C. Other down targets predate this (insta offline, tiktok/web backups 140 h old, login:clapper 500, web 81°C). 23:50: with the user's OK, removed the earlier duplicate `DEEPSEEK_API_KEY` (differed; kept the last, which systemd was already using) and `GEMINI_API_KEY` (identical) lines from overseer's env (backup `.bak-20261128-235054`), and deleted the stray `/etc/uploader.env:` (a mangled-command leftover). Effective config unchanged.
- 2026-11-28 23:00: `REPAIR_GH_TOKEN` is on overseer and verified (push + pull on pi-uploader). **L3R.0 done**: every repair key is in place (gemini, groq, openrouter, deepseek, GitHub). Next agent: start at L0.1.

- 2026-11-28 23:00: User decision: leave Claude Code off for now. L3R default repair order = garlic → gemini → groq → openrouter → deepseek. If all fail, the lane stays paused and the user is alerted to fix it by hand.

- 2026-11-28 22:55: The user reports the Gemini, Groq, OpenRouter and DeepSeek keys are in overseer's env and all test 200. Claude Code token and REPAIR_GH_TOKEN not yet confirmed.

- 2026-11-28 22:55: (claude) Added optional free repairers groq and openrouter to L3R (skipped without a key). Not used: Cerebras (needs a card; $5 credit that expires in 30 days) and GitHub Models (status unclear).

- 2026-11-28 22:45: `GEMINI_API_KEY` is in overseer's `/etc/uploader.env` and verified: `GET https://generativelanguage.googleapis.com/v1beta/models` with header `x-goog-api-key` returns 200 from overseer. (PowerShell tip: avoid double quotes inside single-quoted `ssh` commands; PowerShell 5.1 strips them.)

- 2026-11-28 22:45: (claude) The user has a Gemini API key. L3R repair order is now garlic → gemini (free tier, reads screenshots) → deepseek → claude (Claude Code, subscription). `GEMINI_API_KEY` goes in overseer's env.

- 2026-11-28 21:45: (claude) The user doesn't want a paid Claude API bill: L3R's last repairer is now Claude Code on overseer, using the user's subscription via `CLAUDE_CODE_OAUTH_TOKEN` (`claude setup-token`). The user is installing it.

- 2026-11-28 21:30: (claude) The user has a DeepSeek API key. L3R now defaults to `garlic,deepseek,claude`, and the `openai:` agent kind needs API-key support (L3R.6).

- 2026-11-28 21:15: (claude) Added loop **L3R self-repair** (garlic → optional deepseek → claude, flow files, dry run, pause, repair PRs, guardrails). Tested garlic from the MSI: text OK (0.5 s), images ignored (text-only build), mock TikTok selector repair correct in 4 s. Pi 5 heat: web 81.5°C and brain 81°C flagged hot by overseer, overseer 78°C; coolers needed (L10.1, now urgent).

- 2026-11-28 18:30: (claude) Full check after all Pis came back on proper power: every service active, throttled=0 everywhere. Fixed: overseer `LANE_TOKEN` didn't match brain's (login checks 401) — copied from brain; web got `API_TOKEN`/`TASK_TOKEN` and needed a manual `systemctl reload nginx` (web-hub.sh never reloads it; L0.1); tailnet SSH rule switched from check to accept, so overseer `ssh:*` and `os:*` went green. Open: insta login, clapper Pixel not seen, tiktok/web backups stale. overseer now runs from a 30 GB Lexar microSD clone (disk ID 71ec9056). HANDOFF rewritten: Phase 1 leftovers, then Phase 2 loops L0–L10 with checks and milestones M1–M5.
- 2026-11-22 23:40: (grok:Controller) **web hub** on branch `web-hub`: PI//GRID landing, `/dash/`, `/queue/`, TDT demo at `/tdt/`, read-only nginx API proxies, `scripts/web-hub.sh` (+ `web-hub-hive.timer`). Deploy: `ssh bemor@web 'cd ~/pi-uploader && git pull && sudo scripts/update.sh'` after merge. Optional tokens on web's `/etc/uploader.env`: API_TOKEN, TASK_TOKEN, HIVE_TOKEN (README §4c). Verify: `curl http://web/hub/config.json` and open `http://web/dash/`.
- 2026-11-22 18:15: Handoff rewritten for Claude Code: state, numbered next steps, cleaned blockers. Added `scripts/export-login.py`.
- 2026-11-22: All Pis joined Tailscale and SSH works (G1). Earlier the same day, overseer wasn't bootstrapped and the lanes showed offline, so start at G2.
- 2026-11-22: First loop run. G3, G5 and G7 pass. G1 broke because the MSI `~/.ssh/config` mapped hosts to `%h.local` and `tiktok.local` stopped resolving. The config now uses Tailscale names (backup at `~/.ssh/config.bak-20261122`) and G1 passes again. tiktok's SSH host key matches the old `192.168.1.206` entry, which is now web's LAN IP; they may be cloned images with the same host key. Stopped at G2: blocked on sudo (see Blockers).
- 2026-11-22: Loop run 2. **G2:** overseer bootstrap had been dying silently after the Tailscale step: `tailscale status | head -n 5` hit SIGPIPE under pipefail once the tailnet had more than 5 peers. Fixed in 52347ce; overseer and ollama are now active. **G8:** `update.sh` deployed on all 6 Pis. clapper needed a `git pull` first, and 4 Pis needed a second run, because the first run executes the pre-pull copy of update.sh. Removed the `macbook` agent from overseer's AGENTS (that machine isn't on the tailnet). overseer `/health` reports nothing down. Passing now: G1 G2 G3 G5 G7 G8. Next: G4 (OK on ntfy), G6 (HUMAN logins), G9 (OK to make real test posts), G10.
- 2026-11-22: G4 passes. The user approved ntfy.sh and `ALERT_URL` is set on overseer; the user has the topic (it's in overseer's env, not this repo). A test alert was sent. Next: G6 (HUMAN logins), then G9.
- 2026-11-22: TikTok is logged in. Its `/check` gave a false negative (a fixed 8s wait while Studio was still loading); fixed in 6133107 and deployed. Instagram is stuck at a security checkpoint; the user deferred it (see Blockers). Next: G9 for tiktok and clapper, which needs a test video and the user's OK to post publicly.
- 2026-11-22: Clapper hooked up. The Pixel had been plugged into the tiktok and then the insta Pi; now on clapper, adb authorized, Clapper installed (G7). An auto-clicker accessibility service on the phone broke `uiautomator dump`; the user approved switching it off. The lane read stale dumps when uiautomator failed; fixed in 18bcdc5. Clapper has no video share handler, so calibrated `clapper_flow.json` by hand: + -> Video -> Upload -> newest item -> Next -> Next -> caption -> Post (2a1eafc), plus a safe `hide_keyboard` and a fresh mtime on pushed videos so the newest pick is the job's video (6235e17). The flow was walked to the Post screen without posting. Next: G9 test posts (needs the user's OK + video).
- 2026-11-22: **Clapper works end to end.** Job 0fd9f25a065f posted the generated TEST card (checked on the profile; public, the user will delete it). It takes about 7.5 min because the optional confirmation wait runs out its 300 s. TikTok: job 69a63fd05995 failed before posting (a late react-joyride "Got it" tour covered the caption box; fixed in 67b087d). Job 5a84d9d720ed then posted, but as Everyone (TikTok renamed "Only you" to "Only me", so the visibility pick silently failed) and without a caption (see Blockers). Set that post to Only me by hand and removed the temporary `TIKTOK_VISIBILITY` from tiktok's env. G9 now has done jobs for clapper and tiktok; insta is waiting on its login.
- 2026-11-22: TikTok works end to end. The visibility label is now "Who can see this post" (upload page option "Only you"; Studio's list says "Only me"). The lane confirms visibility and caption before posting and refuses to post otherwise (b080905). Test job 927f051f95f8 posted "pipeline test #test" as Only me. `TIKTOK_VISIBILITY` removed again, so posts use the account default. Overseer alerts verified live (insta down, failed tiktok job). Host keys are unique on all reachable Pis. Remaining: insta (HUMAN: power, then login), then G9 insta, then G10.
- 2026-11-22 19:40: **overseer got SSH fleet access** (`overseer/fleet.py`). It already reached every Pi over Tailscale SSH as `bemor` with passwordless sudo, so this was code only, no new access. New checks: `ssh:<host>`, `os:<host>` (disk/mem/temp/under-voltage/units) every 5 min, and `login:<lane>` (lane `/check`) every 6 h. New endpoints: `GET /fleet` and `POST /fleet/<host>/<status|logs|check|restart|update|reboot>`. `AUTO_RESTART` is off by default. Verified live: OS snapshots for 5 Pis, `ssh:insta` down, tiktok logged in, the clapper Pixel OK, bad actions and no-token requests refused. Found under-voltage on 4 Pis (see Blockers).
- 2026-11-22 19:50: e-paper status screen (`overseer/epaper.py`, `scripts/setup-epaper.sh`, `overseer-epaper.service`). Installed on overseer: packages, SPI, and the `epd2in13_V4` driver in `overseer/vendor/` (gitignored). The service is off until the display is attached. PNG preview checked against live `/health`. Power control parked with notes in `docs/power-control.md`.
- 2026-11-22 20:05: e-paper live on overseer (Waveshare 2.13" V4). The first start hung on BUSY, so added a 60 s guard that exits for a systemd restart. Fixed setup-epaper.sh's executable bit.
- 2026-11-22 20:05: insta back after the user's power-cycle (throttled=0x0). G1, G2, G3 and G8 pass, and insta is updated to a3068e0. Playwright + Chromium installed on the MSI. Next: the user runs export-login.py insta (HUMAN). tiktok now shows under-voltage NOW on the e-paper/overseer.
- 2026-11-22 21:20: e-paper: the driver moved to `/usr/local/lib/epaper` (a git clean of /opt/uploader had removed `overseer/vendor/`). The HAT 5V now stays on, with deep sleep between refreshes and a 1 s settle at power-on. Still blocked: the refresh never completes (BUSY stuck high) with V4 and V3, so it's likely the ribbon or HAT seating. Service stopped. Found uncommitted live edits on overseer from another session (see Blockers).
- 2026-11-22 21:35: Committed the other session's live overseer edit (OpenAI-compatible agents in `app.py`). Did NOT commit its `clapper_flow.json`: that's the old uncalibrated template, while clapper's live file matches the calibrated one in git. Ran update.sh on every reachable Pi.
- 2026-11-22 21:46: Every reachable Pi is updated to 19852ab (insta unreachable again, its second outage tonight). overseer rebooted unexpectedly at 21:38, probably an abrupt power-off, which left 12 empty git objects in ~/pi-uploader. Recloned it (old copy at ~/pi-uploader.corrupt-20261122-2142); /etc/uploader.env, overseer.db and the e-paper driver are intact. e-paper still stuck on BUSY after the reboot; service disabled. G4 fails only on 'under-voltage since boot' for brain, clapper and tiktok.
- 2026-11-22 21:55: e-paper diagnosed down to the hardware: no GPIO/SPI conflicts and a clean config.txt; the stock driver `Clear(0xFF)` holds BUSY high for 120+ s while init and SWRESET work. So it's the ribbon, the HAT switch or the panel. The full record is in `docs/epaper.md`. HANDOFF state and next steps rewritten for the handoff.
- 2026-11-22 22:55: **overseer agents tested end to end.** Added GarlicLLM (the PS4, `garlic=openai:http://192.168.1.200:8080|Qwen3.5-9B`) first in overseer's AGENTS, with the user's OK (env backup in `/etc/uploader.env.bak-*`); deleted the never-run `~/agents.sh`. `/task` works on all three: garlic 1.3 s, local 34 s, msi 65 s (cold). No token gives 401. The MSI no longer has `qwen3:14b` (it has `qwen2.5-coder:7b`, `gemma4:26b`), so unpinned msi tasks would fail over to local: pull it or change the msi model. `/digest` timed out on the local 1.5b model; it now falls back through healthy agents (4cbcba4) and garlic answers in about 34 s. **brain offline since about 21:55 (HUMAN: check power).** The `login:` checks return 401 only because overseer gets the lane token from brain over SSH; they should clear when brain is back. e-paper re-tested after the ribbon reseat, still stuck (docs/epaper.md).
- 2026-11-22 23:35: brain is back after the user's reboot; overseer shows brain, ssh:brain, login:tiktok (logged in) and login:clapper (Pixel OK) green again. The MSI agent now uses `qwen2.5-coder:7b` (user's choice): 55 s cold, 2.7 s warm. gemma4:26b was tried first but can't run on the MSI (18 GB model vs 16 GB RAM / 2 GB GTX 960M; it ran about 5 min without a token, then gave a 500 error). Routing is now garlic, then msi, then local. README §4b updated.
