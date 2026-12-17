# X lane

FastAPI lane that posts to X (Twitter) via the Pixel phone attached to the **clapper** Pi (same ADB path as the Clapper lane).

## What it supports
- Text posts
- Text + image posts
- Replies to a specific post (tweet URL or status ID)

## Running it
The X lane listens on **port 8101** on the clapper host so it does not collide with the existing Clapper lane on 8100.

On the clapper Pi after `update.sh`:
```bash
# copy and enable the unit (replace __USER__ with the pi user, usually bemor)
sed "s/__USER__/bemor/" /opt/uploader/systemd/uploader-lane-x.service | sudo tee /etc/systemd/system/uploader-lane-x.service
sudo systemctl daemon-reload
sudo systemctl enable --now uploader-lane-x
```

Brain defaults to `LANE_X=http://clapper:8101`. Confirm with:
```bash
curl -H "Authorization: Bearer $LANE_TOKEN" http://clapper:8101/check
curl http://brain/health   # should list x
```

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

## Calibration
X's UI changes. When a step fails, a screenshot lands in `~/uploader-work/debug/`.
Walk the screens by hand and run:
```bash
cd /opt/uploader && ./venv/bin/python -m lanes.x.dump_ui
```
Then edit `lanes/x/x_flow.json`. New posts use `steps`. Replies use `reply_steps` (the lane opens the tweet first, then those steps tap Reply instead of Compose). A step with `"when": "image"` runs only when the job has a photo.

Optional: install ADBKeyBoard on the phone for full emoji/unicode support.
