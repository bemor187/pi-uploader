# X lane

FastAPI lane that posts to X through x.com with Playwright Chromium. It runs on the **clapper** Pi, port **8101**, and does not use the Pixel. The Clapper lane keeps the phone.

## What it supports
- Text posts
- Text + up to 4 images in one post (jpg, png, webp; a GIF goes on its own)
- Replies to a status id or an `x.com` / `twitter.com` status URL
- Quote posts of a status id or status URL
- A read-only look at a post's view count and replies (`GET /x/replies` on brain)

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

# carousel: up to 4 images in one post, in the order given
curl -X POST http://brain/upload \
  -H "Authorization: Bearer $API_TOKEN" \
  -F "file=@slide-1.png" -F "file=@slide-2.png" -F "file=@slide-3.png" -F "file=@slide-4.png" \
  --form-string "caption=4 lessons from 15 years of crunch" \
  --form-string "platform=x"

# reply
curl -X POST http://brain/upload \
  -H "Authorization: Bearer $API_TOKEN" \
  --form-string "caption=Agreed" \
  --form-string "platform=x" \
  --form-string "reply_to=https://x.com/user/status/1234567890"

# quote post (send reply_to or quote, not both)
curl -X POST http://brain/upload \
  -H "Authorization: Bearer $API_TOKEN" \
  --form-string "caption=136 views in a day. Scoreboard below" \
  --form-string "platform=x" \
  --form-string "quote=https://x.com/user/status/1234567890"
```

Brain checks `reply_to` and `quote` at `/upload` and answers 400 if either isn't a status id or an `x.com` / `twitter.com` status URL.

## Several images
Repeat `file` (or `media_url`, below) up to 4 times. X shows them in the order sent. A GIF must be the only image. A carousel of 5 or more slides goes out as a first post with 4 images and a reply with the rest (send the first job's `post_url` as the reply's `reply_to`).

## Quote posts
The lane opens the post, presses its Repost button to open the menu, and picks **Quote**. It never presses Repost itself. Every later step stays inside the quote dialog, so the post can't go out as a plain reply. After posting it checks that X's request carried the quoted post; if it can't see that, the job is still `done` and `detail` has a `warning`. Selectors are the `quote_open`, `quote_item` and `dialog` steps in `x_flow.json`.

## Media from another machine (`media_url`)
Instead of uploading the file, send `media_url` (repeatable, up to 4 for X). Brain downloads it itself. It's off until you list hosts in `/etc/uploader.env` on brain:

```bash
MEDIA_URL_HOSTS=web,m3        # exact host names, comma separated
MEDIA_URL_MAX_MB=25           # per file
```

Brain only fetches `http`/`https` URLs on those hosts, never follows a redirect, checks the type the server sends (`image/*` or `video/*`) and the size, and answers 400 or 413 before anything is queued. Send `file` or `media_url`, not both.

```bash
curl -X POST http://brain/upload -H "Authorization: Bearer $API_TOKEN" \
  --form-string "media_url=http://web/files/crunch-1.png" \
  --form-string "media_url=http://web/files/crunch-2.png" \
  --form-string "caption=Crunch, in two slides" --form-string "platform=x"
```

## Reading replies and views (read-only)
```bash
curl -s -H "Authorization: Bearer $API_TOKEN" \
  "http://brain/x/replies?status=https://x.com/user/status/1234567890&limit=50"
```

It answers with the post's `views`, `reply_count`, `like_count`, `repost_count`, `quote_count`, and `replies` (`status_id`, `handle`, `text`, `created_at`, `url`). A reply's `url` works as `reply_to`. The lane opens the post in its logged-in browser, reads the data X's own page loads and scrolls; it never clicks, types or posts. Replies X hides behind "Show more replies" are not read. It answers 409 while the lane is posting.

## Brain and lane versions
The lane lists what it can do in `/health` (`features`). Brain checks that list before it sends a multi-image or quote job, so an older lane fails the job with "update the lane's Pi" instead of posting the wrong thing. Update brain and clapper together.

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


## Two X accounts: @Beemore187 (default) and @BemorLabs (Premium)

`POST /upload` takes an optional `account` field, only with `platform=x`:

- omitted or `beemore187`: the original behavior, profile `~/uploader-profiles/x`, 280-character limit.
- `bemorlabs`: a separate persistent profile `~/uploader-profiles/x-bemorlabs`, captions up to 25,000 characters.
  If that profile is not signed in as @BemorLabs, the job fails with `login required`.

`file` may repeat for 1 to 4 images (jpg, png, webp, gif; a GIF must be alone). Video is rejected.
Before Post, the lane checks that the whole caption, newlines included, is in the composer.

`POST /x/dryrun` on brain takes `file` (repeatable), `caption`, `account`, `reply_to`, `quote`,
composes the post and stops before Post. Nothing is queued or posted. It returns `text_verified`,
`text_chars`, `images` and a screenshot path on the lane Pi.

Sign in @BemorLabs: from a device on the tailnet open
`http://clapper:8101/login?account=bemorlabs&token=LANE_TOKEN`, sign in to X as @BemorLabs in the
noVNC window, then open `http://clapper:8101/login/done?token=LANE_TOKEN`.
Check with the lane's `GET /check-account?account=bemorlabs`.

Brain only sends a non-default account to a lane whose `/health` lists `accounts`.
