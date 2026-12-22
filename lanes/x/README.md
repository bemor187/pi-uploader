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
Send `caption` and `reply_to` with `--form-string`. With `-F`, curl reads a value that starts with `@` as a file name (and `<` as a file to read), so a caption like `@someone here you go` fails or sends the wrong text. Only the file field uses `-F "file=@..."`.

```bash
# text only
curl -X POST http://brain/upload \
  -H "Authorization: Bearer $API_TOKEN" \
  --form-string "caption=@someone here's the thread you asked for" \
  --form-string "platform=x"

# image + text
curl -X POST http://brain/upload \
  -H "Authorization: Bearer $API_TOKEN" \
  -F "file=@photo.jpg" \
  --form-string "caption=Nice shot" \
  --form-string "platform=x"

# reply
curl -X POST http://brain/upload \
  -H "Authorization: Bearer $API_TOKEN" \
  --form-string "caption=Agreed" \
  --form-string "platform=x" \
  --form-string "reply_to=https://x.com/user/status/1234567890"
```

## Approval
Every X job starts as `draft` and brain never sends it to the lane until you approve it. Open `http://web/queue/` on the tailnet, check the caption, and press **approve** (or **reject**). The first press asks for brain's `APPROVE_TOKEN` and keeps it in that browser only. From a shell on the tailnet:

```bash
curl -X POST -H "Authorization: Bearer $APPROVE_TOKEN" http://brain/approve/<job_id>
curl -X POST -H "Authorization: Bearer $APPROVE_TOKEN" http://brain/reject/<job_id>
```

`APPROVE_TOKEN` lives in `/etc/uploader.env` on brain and must differ from `API_TOKEN`, so an agent that can queue posts can't approve them. Keep it out of agent prompts and memory. If it's missing or equal to `API_TOKEN`, approve answers 503 and drafts stay held. `POST /retry/<id>` on a failed X job puts it back to `draft`, because the first try may have posted. `X_REQUIRE_APPROVAL=0` turns the hold off.

## Caption length
Brain rejects an X caption over `X_MAX_CHARS` (default 280) with a 400 at `/upload`, before anything is queued. The count follows X's rules closely but not exactly: every link counts 23, most CJK characters and emoji count 2. Set `X_MAX_CHARS` higher in `/etc/uploader.env` on brain and clapper if the account allows longer posts, or `0` to turn the check off. The lane runs the same check, so a too-long caption never fails as a flow error and never pauses the X lane.

## Reply chains (carousels)
When an X job is done, `GET /status/<job_id>` has `post_id` and `post_url` for the post it created. Send that `post_url` as `reply_to` for the next post in the chain, once the previous job is `done`:

```bash
curl -s -H "Authorization: Bearer $API_TOKEN" http://brain/status/$JOB | jq -r .post_url
# -> https://x.com/<handle>/status/<id>
```

The lane reads the id from X's own reply to the Post click, and falls back to the link in the "Your post was sent" toast. If neither has it, the job is still `done`, `post_id` is `null`, and the lane's response in `detail` carries a `warning`; find the post on the profile before you chain the next one.
