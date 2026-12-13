# Shared headless browser

Checked from MSI (`100.67.77.108`) on 2026-12-13. Tailscale 1.104.7, `BackendState=Running`.

## Endpoint

**Unknown.** No host was shown to be a shared Chrome DevTools (CDP) or Playwright browser server.

What was checked:

- `tailscale status --json` peers, plus this PC: brain, tiktok, insta, clapper, web, overseer, msi, grokbot-user-419654031, brians-macbook-air, and Brian's S25+ (`brians-s25`).
- On brain, tiktok, insta, clapper, web, and overseer: `ss -tlnp` (with `sudo -n`), process list, systemd unit names, docker, and `tailscale serve` / `funnel`. No `chromium`, `chrome`, `playwright`, or `browserless` process was running. No unit name matched those words. `tailscale serve` and `funnel` reported no serve config. Playwright's Chromium builds are installed on the lanes and are started inside `uploader-lane` for a job. They were not listening.
- On MSI: `netstat` listeners and process command lines. `@playwright/mcp@0.0.86` is a local stdio MCP process (`--headless`, no `--port`). Loopback port 9222 was not listening.
- On `brians-macbook-air`: SSH as `bemor` to port 22 failed (`banner exchange: Connection to UNKNOWN port -1: Connection refused`) after TCP setup, so `lsof` was not run. A TCP connect scan of ports 1–65535 from MSI found listeners, and none of them answered as CDP.
- On grokbot-user-419654031: ping worked via DERP. SSH to port 22 timed out at 8 seconds. Candidate ports 22, 80, 443, 3000, 3333, 5000, 5900, 6080, 8000, 8080, 8100, 8200, 8765, 9222, 9223, 9229, and 9333 did not accept a connection within 1.5 seconds.
- On Brian's S25+: ping worked via DERP. Those same candidate ports did not accept a connection within 1.5 seconds. A full process list was not available.

`brians-macbook-air` (`100.121.201.75`, OS reported as macOS, created 2026-12-02) is the only Mac on the tailnet. It is online. Board model is unknown, so this page does not call it an M3. It does serve self-hosted Postiz: `https://brians-macbook-air.tail85ba4a.ts.net/auth` returns title `Postiz Register` behind `nginx/1.22.1`. Port 4007 is the same nginx redirect to `/auth`.

Other listeners seen on that Mac, and why they are not the browser:

| Port | What answered | Browser? |
|---|---|---|
| 443, 4007 | Postiz, redirect to `/auth` | No. `/json/version` also redirects to `/auth` |
| 1234 | Express JSON API. `GET /v1/models` listed `llama-3.1-8b-instruct` and `qwen/qwen3-vl-4b` | No. `GET /json/version` returned `{"error":"Unexpected endpoint or method. (GET /json/version)"}` |
| 7233 | HTTP/2 settings frame | No HTTP browser protocol. Port number matches Temporal's default frontend. Process name was not read |
| 8080 | Temporal UI (SvelteKit). Page text includes namespaces, workflow batches, and "Codec Server browser endpoint" | No. That "browser" string is the Temporal UI talking about the user's browser |
| 49637 | WebSocket. Plain HTTP is `426 Upgrade Required`. A WebSocket upgrade without credentials is `401 Unauthorized` | Not confirmed. See the test below |
| 41343 | Express. `Cannot GET /` and `Cannot GET /json/version` | No |
| 57699 | `SSH-2.0-OpenSSH_9.6p1 Ubuntu-3ubuntu13.16`. `bemor` with this PC's `id_ed25519` got `Permission denied (publickey)` | No |
| 65234 | Tailscale peer API (`invalid peerapi request`). Matches `PeerAPIURL` in `tailscale status --json` | No |
| 53 | No HTTP payload | No |
| 53454 | Accepted TCP, returned no bytes to an HTTP request | Unknown protocol. Not CDP |
| 9222 | Connect failed | No |

How the service starts, whether it binds `0.0.0.0`, and which Tailscale IP it binds: **unknown** for any browser, because no browser process was found and the Mac shell was not available.

## Auth

**Unknown** for a shared browser, because no CDP or Playwright server was confirmed.

The websocket on `100.121.201.75:49637` rejects an upgrade that carries no credentials. The response is `401 Unauthorized` with no `WWW-Authenticate` header. The token name, header, and path are unknown. No token was guessed.

Postiz on 443 redirects anonymous HTTP to `/auth`. That is the Postiz login wall, not a browser token.

`GET http://100.121.201.75:1234/v1/models` returned the model list with no `Authorization` header. That is an LLM API, not the browser. Bind address is unknown. Whether Tailscale Funnel publishes it is unknown (`tailscale funnel status` was not run on the Mac).

## Connect test (failed)

Run from MSI on 2026-12-13. Playwright Python 1.65.2 and Playwright Node 1.66.0-alpha-2026-11-18. Nothing below opened `https://example.com` or printed a page title. Do not treat this host as a working browser.

CDP:

```text
$ curl.exe -sS -D - --max-time 8 http://100.121.201.75:49637/json/version
HTTP/1.1 426 Upgrade Required
Content-Length: 16
Content-Type: text/plain
Date: Sun, 13 Dec 2026 14:04:00 GMT
Connection: keep-alive
Keep-Alive: timeout=5

Upgrade Required
```

```text
$ curl.exe -sS -D - --max-time 8 http://100.121.201.75:9222/json/version
curl: (7) Failed to connect to 100.121.201.75 port 9222 after 2301 ms: Could not connect to server
```

Python (`chromium.connect` and `chromium.connect_over_cdp`):

```text
CONNECT_FAIL ws://100.121.201.75:49637/ Error BrowserType.connect: WebSocket error: ws://100.121.201.75:49637/ 401 Unauthorized
Unauthorized
Call log:
  - <ws connecting> ws://100.121.201.75:49637/
  - <ws unexpected response> ws://100.121.201.75:49637/ 401 Unauthorized
Unauthorized
  - <ws error> ws://100.121.201.75:49637/ error WebSocket was closed before the connection was established
  - <ws connect error> ws://100.121.201.75:49637/ WebSocket was closed before the connection was established
  - <ws disconnected> ws://100.121.201.75:49637/ code=1006 reason=

CDP_FAIL Error BrowserType.connect_over_cdp: Unexpected status 426 when connecting to http://100.121.201.75:49637/json/version/.
This does not look like a DevTools server, try connecting via ws://.
Call log:
  - <ws preparing> retrieving websocket url from http://100.121.201.75:49637
```

Node (`chromium.connect` and `chromium.connectOverCDP`) against the same URL:

```text
NODE_CONNECT_FAIL
browserType.connect: WebSocket error: ws://100.121.201.75:49637/ 401 Unauthorized
Unauthorized
Call log:
  - <ws connecting> ws://100.121.201.75:49637/
  - <ws unexpected response> ws://100.121.201.75:49637/ 401 Unauthorized
Unauthorized
  - <ws error> ws://100.121.201.75:49637/ error WebSocket was closed before the connection was established
  - <ws connect error> ws://100.121.201.75:49637/ WebSocket was closed before the connection was established
  - <ws disconnected> ws://100.121.201.75:49637/ code=1006 reason=

NODE_CDP_FAIL
browserType.connectOverCDP: Unexpected status 426 when connecting to http://100.121.201.75:49637/json/version/.
This does not look like a DevTools server, try connecting via ws://.
Call log:
  - <ws preparing> retrieving websocket url from http://100.121.201.75:49637
```

The scripts that produced that output:

```python
import asyncio
from playwright.async_api import async_playwright

async def main():
    async with async_playwright() as p:
        browser = await p.chromium.connect("ws://100.121.201.75:49637/", timeout=8000)
        page = await browser.new_page()
        await page.goto("https://example.com", timeout=15000)
        print(await page.title())
        await browser.close()

asyncio.run(main())
```

```javascript
const { chromium } = require("playwright");

(async () => {
  const browser = await chromium.connect("ws://100.121.201.75:49637/", { timeout: 8000 });
  const page = await browser.newPage();
  await page.goto("https://example.com", { timeout: 15000 });
  console.log(await page.title());
  await browser.close();
})();
```

Both threw before `goto`. The CDP variants (`connect_over_cdp` / `connectOverCDP` on `http://100.121.201.75:49637`) threw the 426 error above.

## One context per agent

When a real endpoint exists, each agent opens one browser context, does its work, and closes that context before it exits. Sharing one context across agents mixes cookies and pages. Close the context in a `finally` block so a failed navigation still releases it. Close the browser connection only if this agent opened it.

```python
context = await browser.new_context()
try:
    page = await context.new_page()
    # this agent's work only
finally:
    await context.close()
```

This rule was not exercised on 2026-12-13. No connection stayed open.

## Security

No confirmed browser port was found listening without authentication.

`100.121.201.75:49637` is reachable from MSI on the tailnet and it does demand credentials for a WebSocket upgrade. Its bind address (`0.0.0.0` versus the Tailscale IP versus localhost) is unknown. Public reachability is unknown, because `tailscale funnel status` could not be run on the Mac.

Proposed fix, **not applied**: on the Mac, identify the process that owns port 49637. If it is the shared browser and it listens on `0.0.0.0`, bind it to the Tailscale address `100.121.201.75` or keep a token on the WebSocket. Do not restart the service or change a firewall until that process is known.

`100.121.201.75:1234` answered `/v1/models` with no token. Proposed fix, **not applied**: bind that API to the Tailscale IP or require a token. This is separate from the browser.

## Overseer

`scripts/setup-fleet-ssh.sh` installs `~/.ssh/overseer_fleet` on brain, tiktok, insta, clapper, and web only. It does not change Tailscale SSH. The script tells you not to run `tailscale set --ssh=false` until those five keys work.

- **brians-s25** is an Android phone. Port 22 did not accept a connection. It does not take the fleet key or `sudo tailscale set --ssh=false`. Leave it out of the Pi fleet script.
- **brians-macbook-air** is not in that script. Port 22 did not yield a shell. Port 57699 is Ubuntu OpenSSH and rejected `bemor`'s key. Before overseer can monitor it: get a shell, append `~/.ssh/overseer_fleet.pub` to that account's `authorized_keys`, add the host to `PEERS` in `scripts/setup-fleet-ssh.sh`, and only then decide about `sudo tailscale set --ssh=false`. Nothing here was changed.

## Known limits

- The Mac board model is unknown. SSH never reached `sysctl` or `lsof`.
- High ports on the Mac were observed once. Tailscale's peer API port is random; the others were not rechecked after a reboot.
- Lane Chromium is per job, on the Pi, with no remote-debugging port in `lanes/common/browser.py`. An idle lane has no browser to attach to.
- grokbot and the phone were checked only on a short port list. A full listen table needs a shell those hosts did not provide.
- Web's `python -m jobbot.cli serve --host 0.0.0.0 --port 8765` is a separate process. It was not a browser protocol and was not connect-tested.
- MSI's Playwright MCP is stdio for this Grok process. It is not a tailnet endpoint.
