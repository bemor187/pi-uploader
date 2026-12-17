# X lane

FastAPI lane that posts to X through x.com with Playwright Chromium. It runs on the **clapper** Pi, port **8101**, and does not use the Pixel. The Clapper lane keeps the phone.

## What it supports
- Text posts
- Text + image posts (jpg, png, webp, gif)
- Replies to a status id or an `x.com` / `twitter.com` status URL

Video is rejected.

## Running it
On the clapper Pi after `update.sh` (that install also fetches Playwright Chromium on this host):

```bash
sed -e "s/__USER__/bemor/" -e "s|__LAUNCHER__ ||" \
  /opt/uploader/systemd/uploader-lane-x.service | sudo tee /etc/systemd/system/uploader-lane-x.service
sudo systemctl daemon-reload
sudo systemctl enable --now uploader-lane-x
curl -H "Authorization: Bearer $LANE_TOKEN" http://clapper:8101/check
```

`check` should report `"logged_in": true`. If it does not, log in from your PC (X often rejects a login that starts on the Pi):

```bash
python scripts/export-login.py x
```

Or open `http://clapper:8101/login?token=$LANE_TOKEN` from a phone on the tailnet, sign in, then open `http://clapper:8101/login/done?token=$LANE_TOKEN`.

If X blocks headless Chromium, set `HEADLESS=0` in `/etc/uploader.env` and put `/usr/bin/xvfb-run -a` in front of the uvicorn command in the unit.

## Selectors
`lanes/x/x_flow.json` holds the composer, file input, attachment preview, and Post button. The defaults are X's `data-testid` hooks (`tweetTextarea_0`, `fileInput`, `tweetButton`). When a step breaks, the screenshot is in `~/uploader-work/debug/`.

## Submitting jobs from brain
```bash
# text only
curl -X POST http://brain/upload \
  -H "Authorization: Bearer $API_TOKEN" \
  -F "caption=Hello from the stack" \
  -F "platform=x"

# image + text
curl -X POST http://brain/upload \
  -H "Authorization: Bearer $API_TOKEN" \
  -F "file=@photo.jpg" \
  -F "caption=Nice shot" \
  -F "platform=x"

# reply
curl -X POST http://brain/upload \
  -H "Authorization: Bearer $API_TOKEN" \
  -F "caption=Agreed" \
  -F "platform=x" \
  -F "reply_to=https://x.com/user/status/1234567890"
```
