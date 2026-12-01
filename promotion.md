# promotion.md — pi-uploader

Last reviewed: 2026-11-30 20:36 (America/New_York).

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
- **Only 1 of 3 lanes is usable tonight (checked 2026-11-30 19:55 ET).** TikTok's `/check` returned `logged_in: true`. The Instagram Pi is still off the tailnet (last seen ~9:38 PM ET on 2026-11-28). Clapper's lane process is up, but `/check` returns HTTP 500: the Pixel is on USB (`18d1:4eea`) and ADB reports no device.
- **Not self-healing on the fleet.** The repair code exists on a branch and `AUTO_REPAIR` is off. No live drill has run. `AUTO_RESTART` is off. The L3 / L3R boxes stay open. A mock TikTok selector repair was tested with Garlic on 2026-11-28 (first try, about 4 seconds, corrected step JSON only). That mock is not a live lane fix.
- Claude Code 2.1.332 was installed on the overseer on 2026-11-28 and a subscription token test returned READY. Claude Code is **deferred** from the default repair order (Brian's decision that night). Default planned order is garlic, then gemini, groq, openrouter, deepseek. This is staging, not a live repairer.
- Loop L0 (housekeeping) closed overnight into 2026-11-29: nginx on the web box actually reloads, README hardware rows match the current Pi 5s, `goals.sh` gained P-checks. PR #5 merged.
- Nightly backups on brain, tiktok, clapper and web succeeded on their own in the 03:40–03:57 ET window on 2026-11-30, and those archives are on overseer. The earlier "134 h stale" gap was real; it is not the current state of those four. Instagram's Pi is still offline, so its newest archive is from 2026-11-28. Overseer is back (boot 20:09 ET, checked 20:36 ET, root already 29G, 74.1°C, no throttle flag). Fleet SSH from overseer still needs a browser check, so the monitor cannot restart another Pi until that is approved.
- Heat is a real problem. brain measured 82.3°C at 7:56 PM ET (`throttled=0xe0000`, soft temp limit already hit). tiktok and clapper were about 51–52°C with no throttle flags. Coolers are planned, not done.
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
