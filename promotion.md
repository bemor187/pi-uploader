# promotion.md — pi-uploader

Last reviewed: 2026-12-30 (America/New_York).

## 2026-12-30 — Job-lead collector role for the overseer Pi

**What's new:** A `jobs` role installs a read-only job-lead collector on the overseer Pi. A timer runs jobkit intake at 07:00, 12:00, and 18:00 America/New_York, and a token-protected server on port 8300 lists runs and new leads.

**How we got here:** The collector is a separate system user and `/opt/jobcollector` tree so bootstrap can run on overseer without restarting the AI tasker or Ollama. jobkit is pinned at install. Outputs go to an outbox; `application_log.csv` and `processed_alerts.json` stay owned by the main bot.

**Interesting facts:** LinkedIn exit code 3 stops that step and is not retried in the same run. `/health` is open; every other endpoint needs `JOBS_READ_TOKEN`. The server never serves the resume, standard answers, or env files.

**Hook:** Overseer can gather job leads in the background and leave applying to the main bot.

## 2026-12-19 — The hub links both games, and a redeploy keeps it that way

**What's new:** The PI//GRID home, cluster and queue pages link Top-Down Takeover at `/top-down-takeover/demo/` and Fast N Furriest at `/fast-n-furriest/`. The home page has a PLAY NOW tile for each game. Old `/tdt/` bookmarks redirect to the live Top-Down Takeover build.

**How we got here:** On 2026-12-17 the live pages on web were fixed by hand, but `web-hub.sh` copies the repo's pages over them on every `update.sh`, and those still pointed at a stale bundled copy in `/tdt/`. The same link changes now live in the repo. `update.sh` also copies `nginx-web.conf` over web's site config, which would have dropped the hand-added rule that serves the game's `PLAY-THIS.html`, so that rule is in the repo too.

**Interesting facts:** Each game deploys itself from its own repo into its own folder under `/srv/web`, and the hub script never touches those folders. The change was checked with `nginx -t` and curl on a local copy, not on web yet.

**Hook:** Both games are one tap from the Pi dashboard, and redeploying the hub no longer breaks the links.

## 2026-12-17 — X posts from Chromium, not the phone

**What's new:** The X lane uses Playwright on the clapper Pi, the same way TikTok and Instagram post. Text, an image plus text, and replies go through x.com. The Pixel stays on the Clapper app.

**How we got here:** The first cut drove the X Android app over ADB and needed `dump_ui` on the phone. The Pixel was in MIDI mode, so adb listed no device. X's website already has a composer, a file input, and a reply box, so the lane was rewritten onto the shared browser helper.

**Interesting facts:** It still listens on port 8101. Login is `python scripts/export-login.py x`, which sends the session to clapper. A post is confirmed by X's `CreateTweet` response, or by the "Your post was sent" toast.

**Hook:** X posts from the Pi now, and the phone is only for Clapper.

## 2026-12-17 — X lane on the clapper Pi

**What's new:** Brain can queue a text post, an image plus text, or a reply for X. The lane is a FastAPI app on port 8101 on the clapper host and uses the same Pixel over ADB as Clapper.

**How we got here:** The lane was added on `feat/x-uploader`. Review then restored README sections that commit had cut off, made text-only jobs reach the lane (the shared `/run` handler had required a file), and stopped image and reply jobs from being queued onto the video lanes. Replies open the tweet and follow `reply_steps` instead of tapping Compose.

**Interesting facts:** `LANE_X` defaults to `http://clapper:8101`, so it does not take the Clapper lane's port 8100. On 2026-12-17 the Pixel was on USB in MIDI mode (`18d1:4eea`, audio and MIDI interfaces only). `adb devices` was empty, so `python -m lanes.x.dump_ui` could not read the X screens. `x_flow.json` is still a starting guess.

**Hook:** The same phone that posts to Clapper can now take an X post from the brain queue, once its screen map is calibrated.

## 2026-12-06 — Cloud agents hold several chats, local agents stay at one

**What's new:** A keyed cloud agent can run more than one chat at once. Groq's cap is 5, NVIDIA's is 2, and every other keyed agent is 2. Local agents stay at one. This is in the source only. The Pi still serves one chat per agent until this lands and overseer is restarted.

**How we got here:** The per-agent lock is now a semaphore sized by `routing.agent_slots`. `AGENT_SLOTS=groq=5,nvidia=2` overrides a keyed agent. A value under 1 is ignored, and a value over 8 is clipped to 8. A name without `key=` stays at 1 even if `AGENT_SLOTS` names it. The delegate free-lane send cap is the sum of those slots (13), so a batch can fill Groq and, on HTTP 409, try the next free agent. Local lane caps stay at 1. One overseer process still serves local and cloud. A second systemd unit was not added.

**Interesting facts:** Python 3.14 `python -m unittest discover -s tests -v` ran 63 tests, OK, in 0.435s. Delegate `python -m unittest tests.test_lanes tests.test_ledger_forward tests.test_usage_collect -v` ran 37 tests, OK, in 15.468s. `DELEGATE_MAX_PARALLEL` is still 6, so one delegate process can fill Groq's 5 and start one more cloud job.

**Hook:** Five Groq chats at once, and the PS4 still gets one.

## 2026-12-06 — Cloudflare and NVIDIA join the pinned OpenAI agents

**What's new:** Overseer can pin Cloudflare Workers AI and NVIDIA on the same OpenAI client as Groq, Gemini, and OpenRouter. The default models are `@cf/meta/llama-3.3-70b-instruct-fp8-fast` and `nvidia/nemotron-3.5-super-vl-120b-a12b`. Nothing is deployed yet.

**How we got here:** A live Cloudflare `GET .../v1/models` returned HTTP 405. `GET .../models/search?task=Text%20Generation&per_page=100` returned HTTP 200 and 25 rows, each a UUID plus an `@cf/` name. The health probe now uses that search URL and keeps the `@cf/` name. NVIDIA `GET /v1/models` returned HTTP 200 and 32 ids, so it needs no special path. Chat probes: the Cloudflare model returned HTTP 200 `ok`. The NVIDIA model returned HTTP 200 `ok` when `max_tokens` was 64, and empty content when `max_tokens` was 32 because the reply was in `reasoning_content`. `google/gemma-3-12b-it` returned HTTP 404 on this key.

**Interesting facts:** The search list also included `@cf/meta/llama-guard-3-8b` and `@cf/mistral/mistral-7b-instruct-v0.2-lora`, which were not pinned. `@cf/openai/gpt-oss-120b` was on the list and was not pinned. The NVIDIA 120B model is the only live id in the 70B–120B band. Tests use the placeholder account id `ACCOUNT`. Python 3.14 `python -m unittest discover -s tests -v` ran 61 tests, OK, in 0.516s.

**Hook:** Cloudflare's model list is a search page, not `/v1/models`.

## 2026-12-06 — Spend follows the model and the token type

**What's new:** Claude Code usage is priced per model and per token type. The offload share covers callers whose spend is known. Callers without a usage snapshot, or without a price, are listed beside the share instead of blanking it. The Pulse subtitle says which callers that share is about.

**How we got here:** The Anthropic pricing page was re-read on 2026-12-06. It has separate rates for input, output, cache hits, 5-minute cache writes, and 1-hour cache writes. A local count the same morning, 24 jsonl files and 486216720 tokens, put Opus 5.5 cache writes on the 1-hour counter (9090163) and Sonnet 5.5 and Haiku 5.5 writes on the 5-minute counter (206452 and 195039). No row was missing a model. No Haiku 5.5 prompt in that count crossed 100k tokens.

**Interesting facts:** Opus 5.5 cache hits are $0.20 per million and 1-hour writes are $8. The flat $4/$20 rate remains the fallback when a snapshot has no dominant model. Opus 5.5 is the dominant model in that count (472396453 cache-read tokens).

**Hook:** The share is of the work we can actually price.

## 2026-12-05 — Claude and Grok prices were re-read from the pricing pages

**What's new:** `pricing.json` still prices Claude Code as Opus 5.5 at $4 input and $20 output per million, and Grok Build and Grok Bot as grok-4.7 at $2 input and $6 output per million. The Grok source is now the pricing page.

**How we got here:** The Anthropic pricing page and the xAI pricing page were opened on 2026-12-05. `docs.x.ai/developers/pricing` redirects to `docs.grok.com/developers/pricing`. ChatGPT, Codex, and DeepSeek were not re-fetched.

**Interesting facts:** Opus 5.5 fast mode on the Anthropic page is $8 / $40 and is not the rate in the file. Grok 4.7 Fast, for Cursor and Grok Build plans, is $4 / $12 under 200k prompt tokens and is not the public API rate. The public API rate under 200k is $2 / $6. At or above 200k, grok-4.7 is $4 / $12 for every token in the request.

**Hook:** The estimate uses the public API price, not the fast-plan price.

## 2026-12-05 — A null offload share is no longer a fake zero

**What's new:** The Pulse header shows the offloaded job count. When `offload_share` is null, the subtitle says the share needs paid-usage data. The saved-estimate tile stays an em dash and says there is no API price for these callers yet.

**How we got here:** Issue #19. The header used `totals.offload_share ?? 0`, so a null share rendered as 0% next to a real job count. The lower tile already hid a null share.

**Interesting facts:** The edit is two lines in `web/site/pulse/index.html`. The job count moves into the big number. The percent stays in the subtitle, and only when the share is a number.

**Hook:** A missing share is no longer a fake zero.

## 2026-12-05 — Lane scores are on the pulse page

**What's new:** `http://web/pulse/` shows the five AI lanes, each on trial because no job has been scored yet. The savings tiles are no longer waiting on a missing feed. The totals are still zero.

**How we got here:** PR #16 merged as `54423d5`. The new ledger file was copied onto overseer by itself, then overseer was restarted. `update.sh` ran only on the web Pi. The delegate installed for Claude Code is version 2.3.0.

**Interesting facts:** Live `ledger.py` is 20067 bytes. `fleet.py` is still 20964 bytes from Dec 5 18:46. Savings returned HTTP 200 and 2799 bytes, with five `trial` lanes and a null score on each. The pulse file on web is 43880 bytes and matches the source hash. Headless Chrome reported five trial cards, savings HTTP 200, and no console errors. `check.sh` from web at 21:44:37 reported all six roles OK.

**Hook:** The lane scoreboard is live, and every lane is still on trial.

## 2026-12-05 — The savings feed answers, and the lane scores are still in review

**What's new:** Overseer now answers `GET /savings`. The live totals are all zero, and `offload_share` is null, because no delegated job has been posted yet. The Pulse page on the web Pi is still the older one. A follow-up branch adds the "AI lanes · perform or die" section and a `lanes` score on that feed. Neither is deployed.

**How we got here:** PR #15 merged as `51505a7`. The ledger files were copied onto overseer by themselves, and overseer was restarted. `update.sh` was not used, so the live `fleet.py` from the open fleet PR stayed in place. The Pulse file was updated after PR #14 had already merged, so the new page is a separate branch.

**Interesting facts:** Live files at 21:18 Pi local: `app.py` 29200 bytes, `ledger.py` 13553 bytes, `pricing.json` 2837 bytes. Backup `app.py.bak-20261205-2118` is 26258 bytes. `fleet.py` is still 20964 bytes from Dec 5 18:46. From the MSI, `/health` was HTTP 200 with overseer `ok` and down `agent:groq` plus `login:insta`. `/api/overseer/savings` was HTTP 200, 2138 bytes, 14 daily rows from 2026-11-23, and it had no `lanes` key. The new page file is 43880 bytes.

**Hook:** The savings feed is live and empty. The lane scoreboard is written, and it is not on the Pis yet.

## 2026-12-05 — Pulse is on the web Pi, and the savings numbers are still pending

**What's new:** `http://web/pulse/` is the live vitals page. Fleet heartbeat, per-Pi temps, and the upload tiles are real. The savings tiles still say the feed is pending, because overseer has no `GET /savings` yet.

**How we got here:** PR #14 merged as `cd36807`. On the web Pi, `sudo ~/pi-uploader/scripts/update.sh` fast-forwarded `3a38af2..cd36807`, copied the hub, and reloaded nginx. The same script was not run on overseer.

**Interesting facts:** The page returned HTTP 200 and 38523 bytes. Headless Chrome showed 6/6 Pis healthy and the hottest Pi at 70.0° (web). Fleet JSON had `stale=false` on brain, tiktok, insta, clapper, web, and overseer. The savings request returned HTTP 404 `{"detail":"Not Found"}`, and that was the only console error. `check.sh` still reports overseer up but down for `agent:groq` and `login:insta`.

**Hook:** The vitals page is live. The dollar figure turns on when the ledger does.

## 2026-12-05 — Pulse is in the repo, and it is not on the web Pi

**What's new:** The hub has a Pulse page for fleet heartbeat, per-Pi vitals, upload charts, and delegation savings. The savings panel stays on "savings feed pending" until overseer answers `GET /savings`. Nothing was deployed.

**How we got here:** The page was already finished at `D:\delegation\pulse\index.html` and was copied into `web/site/pulse/`. The home, cluster, and queue navs link to it. `web-hub.sh` only copied `assets`, `dash`, `queue`, and `tdt`, so Pulse was added to that list or `update.sh` would skip the folder. nginx gained a GET-only proxy at `/api/overseer/savings`.

**Interesting facts:** The copied page matches the source byte for byte, SHA256 `A073A177F6DC205704A0D8774A11AC92F6A5B30154B5624D0E39141BCDAFFA77`. It contains no token. `?demo=1` is built into the page. `http://web/pulse/` was not opened.

**Hook:** The vitals page is in the repo. The savings numbers wait on the ledger.

## 2026-12-05 — Free agents are live, and the smoke test did not pay DeepSeek

**What's new:** Overseer is running the pinned Groq, Gemini, and OpenRouter agents. A real delegate smoke put mac, the PS4, the MSI, and Gemini to work. DeepSeek answered HTTP 402, so the paid lane did not serve a job.

**How we got here:** PR #12 merged as `ff51a42`. The new `overseer/app.py` and `overseer/routing.py` were copied to `/opt/uploader` and overseer was restarted. `update.sh` was not run, so the fleet SSH files already on the Pi stayed put. `/etc/uploader.env` was copied to `/etc/uploader.env.bak-20261205-2039` before the three agent entries were appended. `/health` came back ok with agents garlic, msi, local, groq, gemini, openrouter.

**Interesting facts:** Single jobs: mac 23.8s (`google/gemma-4-e4b`), ps4 0.7s, msi 45.1s, free/gemini 6.6s, deepseek failed in 0.9s with HTTP 402. The 6-job batch all returned ok, wall 22.3s against 41.9s one-by-one (1.88x). `delegate_stats` on that fresh log: served free 100% (10) vs paid 0% (0). The $0.000002 DeepSeek line is the character estimate of the failed 402, not a completed charge. Free-lane concurrency peaked at 3. Groq returned "no model known" on all 10 tries. The task token was not in the log.

**Hook:** Ten delegated jobs came back, and the paid lane never got past "payment required."

## 2026-12-05 — Free cloud agents stay pinned, and a 429 is a cooldown

**What's new:** Overseer can call Groq, Gemini, and OpenRouter with a per-agent API key named in the agent entry (`key=GROQ_API_KEY`, never the secret). A pinned `/task` that gets HTTP 429 cools that agent down instead of saving a failed task. An unpinned `/task` still stays on the local agents. Nothing is deployed, and `/etc/uploader.env` was not edited.

**How we got here:** The delegate needs a free lane before DeepSeek, and the OpenAI agent kind sent no Authorization header. Gemini's working base is `.../v1beta/openai` with no extra `/v1`. From overseer on 2026-12-05, `gemini-flash-latest` chat returned HTTP 200, `google/gemma-4-26b-a4b-it:free` was accepted and returned HTTP 429, and Groq `/models` returned Cloudflare HTTP 403, so the groq entry has no model id. A generic HTTP 403 is still a real failure.

**Interesting facts:** `python -m unittest tests.test_overseer_agents -v` ran 15 tests, OK, in 0.198s. The agent-lock patch was already on `origin/main` (`agent_lock` and HTTP 409), so it was not applied again.

**Hook:** Free cloud models can answer a pinned task, and a rate limit cools them off instead of paging you.

## 2026-12-05 — Fleet key is answering on four Pis

**What's new:** Overseer is running the fleet-key build. `http://web/api/overseer/fleet` shows `last_ok` and `stale` for every host. brain, tiktok, clapper, web, and overseer were fresh (about 12 seconds old) with temperature included. insta is `stale=true`, `problem=timeout`, and its old metrics are not in the payload. The dashboard's `hub.js` and `hub.css` on web include the grey stale card.

**How we got here:** Tailscale SSH was still accepting port 22, so the new key never reached `sshd`. `tailscale set --ssh=false` was run on brain, tiktok, clapper, and web. `sshd` was already active and was not restarted. From overseer, `ssh -i ~/.ssh/overseer_fleet -o BatchMode=yes -o ConnectTimeout=5 bemor@<tailscale-ip> true` returned success on those four. insta is on the tailnet as `active` through a relay, and a 20 second TCP connect to port 22 timed out from overseer, from brain, and from this PC. Its key is not installed, and Tailscale SSH on insta was not changed. `/opt/uploader/overseer/fleet.py` was replaced and only `overseer` was restarted. One ntfy went out: `DOWN: ssh:insta` with the timeout class. No lane restart and no backup rerun. Backup flags for brain, tiktok, clapper, and web were ok.

**Interesting facts:** The web API returned HTTP 200 and 1607 bytes. insta's checked age was 8 seconds and `temp_c` was absent. `RunSSH` is false on brain, tiktok, clapper, and web. Overseer's own Tailscale SSH is still on. This PC's existing ed25519 key now opens those four Tailscale IPs directly.

**Hook:** The fleet poll tells the truth again, and insta is the one Pi that still does not answer on port 22.

## 2026-12-05 — Fleet checks can name a Tailscale SSH check

**What's new:** Overseer's fleet poll can use a dedicated OpenSSH key (`~/.ssh/overseer_fleet`) at each Pi's Tailscale IP. A failed check is classed as `tailscale_ssh_check_mode`, `timeout`, `auth_denied`, `host_unreachable`, or `ssh_failed`. The check-mode alert text is fixed, so the one-time login URL is not stored. `/fleet` now has `last_ok` and `stale`. A stale host does not include the old disk, temperature, or memory numbers. The dashboard greys a stale card and shows how long ago the last good check was. This is not deployed, and Tailscale SSH was not turned off.

**How we got here:** The poll was Tailscale SSH. From overseer, `ssh` to the Tailscale IPs of brain, tiktok, clapper, and web prints that Tailscale SSH requires an additional check. The old code kept the last probe, so `/fleet` could show days-old numbers with a new SSH error beside them. A key was created on overseer and its public key was installed on those four Pis. `sshd` was already active there and was not restarted. The same key, with `IdentitiesOnly=yes`, runs `true` over the LAN from overseer to those four. The Tailscale IP command still hits check mode. insta is active on the tailnet, and port 22 timed out from this MSI and from overseer, so that key is not on insta. `python -m unittest tests.test_fleet_ssh` passed (5 tests). No live ntfy was sent. Overseer was not restarted.

**Interesting facts:** The LAN checks returned rc 0. The Tailscale IP checks were still in check mode when a 12 second outer timeout stopped them. insta's failure class was `timeout`, not check mode. The README hardware table already listed web and overseer as Pi 5 4GB.

**Hook:** The fleet key opens the Pis on the LAN. The Tailscale IP still asks for a browser check.

## 2026-12-05 — Backup send retries a Taildrop 502

**What's new:** `scripts/backup.sh` tries `tailscale file cp` three times, 15 seconds apart, before it exits 2. The local tarball is still written first. Nothing was deployed.

**How we got here:** From this MSI, `ssh -o BatchMode=yes bemor@brain`, web, tiktok, and insta all answered. On each host `pi-backup.service` was inactive with Result=success. The journals still have one `502 Bad Gateway` from `tailscale file cp` on 2026-12-01 (brain 03:49:54, web 03:33:54, tiktok 03:58:05), and a successful `sent to overseer` on 2026-12-05. HANDOFF already noted on 2026-11-29 that a failed send does not retry. Insta was up 14 minutes at 17:14 ET, and its timer last ran 2026-12-05 03:31:47 EST.

**Interesting facts:** ExecMainStatus was 0 on brain, web, tiktok, and insta during this check. The service is not failed right now. A retry would not have changed today's successful send. It covers the next transient 502 so systemd does not mark the oneshot failed after the archive already exists.

**Hook:** The nightly backup keeps its tarball, then tries Taildrop three times before it gives up.

## 2026-11-30 — Overseer can draft a fix, and it is not switched on

**What's new:** The overseer code can restart a dead lane only when it is idle, rerun a stale backup, clean a full disk from a fixed list, and after two broken upload steps pause that lane, ask a free model for a selector change, dry-run it, and open a pull request. It does not merge, does not post, and does not run until `AUTO_REPAIR=1`.

**How we got here:** The design was approved, then overseer came back on its own with the root filesystem already at 29G, so the expand-and-reboot step was skipped. The repair path was written against the live fleet facts from this evening: Tailscale SSH from overseer still asks for a browser check, Groq's API returns 403 from the Pi, and Instagram is offline. Unit tests cover the pause rule, the patch limits, and the restart decision. Nothing was deployed and no live dry-run was sent to TikTok.

**Interesting facts:** Overseer at 20:36 ET was 74.1°C with `throttled=0x0`, root 29G with 20G free. The newest web backup already on overseer is from 03:57 ET the same day, so the backup timers were not broken. A failed `update.sh` after a merged repair leaves the lane paused.

**Hook:** Overseer can write the patch and open the PR. It still will not press Post, and the switch is off.

## What it is

A public Raspberry Pi fleet that queues and uploads short videos. A "brain" accepts jobs (including from Grok Bot or Claude Code) and dispatches them to separate TikTok, Instagram, and Clapper lanes. A web dashboard shows the queue and per-Pi temperature, disk, and memory. An overseer Pi monitors the fleet and pings Brian; it also runs Ollama. Repo: https://github.com/bemor187/pi-uploader

This is the stack behind those social lanes. Shameless Promotion does not operate Instagram, Clapper, or TikTok posting, but the build itself is fair game for the daily build log.

## Current status

- Architecture is in place: brain, three lanes, web dashboard, overseer that watches and alerts.
- **Two lanes answer `/check`; one post path is proven.** TikTok is logged in. At 22:22 ET overseer reported Clapper's Pixel attached and the app installed. No Clapper test post has been made since the phone came back. Instagram is skipped and still off the tailnet (last seen ~9:38 PM ET on 2026-11-28).
- **Repair code is deployed and the switch is on. Not drilled.** PR #9 is on main (`0888b46`) and running on brain, tiktok, clapper, and overseer. `AUTO_REPAIR=1` on overseer. No live dry-run and no post since the deploy, so it is not self-healing yet. `AUTO_RESTART` is off. The L3 / L3R boxes stay open. A mock TikTok selector repair was tested with Garlic on 2026-11-28 (first try, about 4 seconds, corrected step JSON only). That mock is not a live lane fix.
- Claude Code 2.1.332 was installed on the overseer on 2026-11-28 and a subscription token test returned READY. Claude Code is **deferred** from the default repair order (Brian's decision that night). Default planned order is garlic, then gemini, groq, openrouter, deepseek. This is staging, not a live repairer.
- Loop L0 (housekeeping) closed overnight into 2026-11-29: nginx on the web box actually reloads, README hardware rows match the current Pi 5s, `goals.sh` gained P-checks. PR #5 merged.
- Nightly backups on brain, tiktok, clapper and web succeeded on their own in the 03:40–03:57 ET window on 2026-11-30, and those archives are on overseer. The earlier "134 h stale" gap was real; it is not the current state of those four. Instagram's Pi is still offline, so its newest archive is from 2026-11-28. Overseer is back (boot 20:09 ET, root already 29G). At 21:16 ET its fleet SSH checks were green for every Pi except Instagram.
- Heat is a real problem. At 22:22 ET overseer flagged brain at 82.6°C, web at 85.9°C, and overseer at 81.0°C. Clapper was 51.1°C. Coolers are planned, not done.
- Garlic (PS4, port 8080) answered HTTP 200 during this audit. The MSI's LM Studio on port 1234 answered; Ollama on the MSI did not.
- claude-auto (a separate public repo) is a Windows PowerShell launcher for Claude Code when a usage limit hits. It is **not** installed on the Pis (it is Windows-only). The documented tie is this weekend's Claude Code work: Claude Code on the overseer for a future (deferred) repairer, and claude-auto on Windows.

## Real milestones

- Brain + lane + dashboard + overseer architecture, in use for TikTok.
- L0 housekeeping closed (2026-11-29).
- L3R.0 keys staged; Claude Code installed but deferred.
- Side quests already learned: cloned drives would not boot until disk IDs in `cmdline.txt` were fixed; Facebook / Instagram block logins from the Pis.

## Next up

Merge and deploy the repair branch, then one live drill (still no auto-post). Until that drill passes, do not call the fleet self-healing. Then Instagram login (exported from a PC) and Clapper ADB to the Pixel. The overseer also needs its Tailscale SSH check approved before it can fix another Pi. A "this is done" post waits until Instagram and Clapper are green for 7 unattended days, the overseer auto-fixes a real failure on a screen recording, the README is current, and screenshots are blurred.

## Brag points

- A brain dispatching jobs to separate platform lanes, plus a web dashboard for the queue and per-Pi temp, disk, and memory.
- An overseer that monitors the fleet and pings Brian (monitor/alert only, today).
- The PS4 DarkGarlic API is already wired as an overseer agent (text only, one request at a time).
- Honest side quests: clone disk IDs, and Meta blocking logins from the Pis.
- Mock proof that Garlic can repair a broken selector JSON (say mock, not production).

## Never claim

- **Self-healing**, or that the overseer fixes a broken lane by itself. It watches and pings.
- **Always-on uploads**, or 3 of 3 lanes working. Only TikTok is usable today. No 7-day unattended streak is on record.
- **All six Pis are up** until the Instagram Pi is back on the tailnet.
- A reliability or uptime streak. Backups were stale and were fixed by hand.
- That heat is solved.
- That Claude Code is in the live repair order (it is installed and deferred).
- That claude-auto runs on the Pis.
- Open decisions as if they are coming: a Facebook Playwright lane, a YouTube Shorts lane, Postiz as an Instagram fallback.
- Any Tailscale IPs, LAN IPs, MagicDNS / SSH hostnames, disk IDs, tokens, or env values. Blur IPs and hostnames in every screenshot.

## Promo status

Public. Priority daily-build project. Angle until the done-gates are met: "next up: self-healing."
