# promotion.md — pi-uploader

Last reviewed: 2026-11-29 (America/New_York).

## What it is

A public Raspberry Pi fleet that queues and uploads short videos. A "brain" accepts jobs (including from Grok Bot or Claude Code) and dispatches them to separate TikTok, Instagram, and Clapper lanes. A web dashboard shows the queue and per-Pi temperature, disk, and memory. An overseer Pi monitors the fleet and pings Brian; it also runs Ollama. Repo: https://github.com/bemor187/pi-uploader

This is the stack behind those social lanes. Shameless Promotion does not operate Instagram, Clapper, or TikTok posting, but the build itself is fair game for the daily build log.

## Current status

- Architecture is in place: brain, three lanes, web dashboard, overseer that watches and alerts.
- **Only 1 of 3 lanes is in a usable login state: TikTok.** Instagram is not logged in (Meta rejects logins made on the Pi; login has to be exported from a PC). The Instagram Pi has been off the tailnet since about 9:30 PM ET on 2026-11-28 (power or Wi-Fi; needs someone on site). Clapper's ADB cannot see the Pixel (USB debugging off or not authorized).
- **Not self-healing.** The overseer monitors and alerts. `AUTO_RESTART` is off. The L3 / L3R repair loop is designed and the repair keys are loaded (L3R.0, 2026-11-28). A mock TikTok selector repair was tested with Garlic (the PS4 9B) on 2026-11-28 (first try, about 4 seconds, corrected step JSON only). It does not fix a live lane when a site changes its upload flow.
- Claude Code 2.1.332 was installed on the overseer on 2026-11-28 and a subscription token test returned READY. Claude Code is **deferred** from the default repair order (Brian's decision that night). Default planned order is garlic, then gemini, groq, openrouter, deepseek. This is staging, not a live repairer.
- Loop L0 (housekeeping) closed overnight into 2026-11-29: nginx on the web box actually reloads, README hardware rows match the current Pi 5s, `goals.sh` gained P-checks. PR #5 merged.
- Stale backups were re-sent by hand early 2026-11-29; tell that as a fix, not as "backups were always current."
- Heat is a real problem (brain and web have been flagged around 81–82°C). Coolers are planned, not done.
- claude-auto (a separate public repo) is a Windows PowerShell launcher for Claude Code when a usage limit hits. It is **not** installed on the Pis (it is Windows-only). The documented tie is this weekend's Claude Code work: Claude Code on the overseer for a future (deferred) repairer, and claude-auto on Windows.

## Real milestones

- Brain + lane + dashboard + overseer architecture, in use for TikTok.
- L0 housekeeping closed (2026-11-29).
- L3R.0 keys staged; Claude Code installed but deferred.
- Side quests already learned: cloned drives would not boot until disk IDs in `cmdline.txt` were fixed; Facebook / Instagram block logins from the Pis.

## Next up

Self-healing (L3 auto-restart + actionable alerts + L3R: when a browser lane breaks, the overseer tries a fix, dry-runs it, and opens a PR; never auto-merges or auto-posts). Then Instagram login (exported from a PC) and Clapper ADB to the Pixel. A "this is done" post waits until Instagram and Clapper are green for 7 unattended days, the overseer auto-fixes a real failure on a screen recording, the README is current, and screenshots are blurred.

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
