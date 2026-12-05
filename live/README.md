# Bounce Bhai Live: 24/7 ball races, chat guesses the winner

A vertical (1080x1920) YouTube live stream that never stops, with no GitHub Actions. Every ~50 seconds:

1. **Vote card (15 s):** the next arena with a countdown. Viewers comment `RED`, `BLUE` or `GREEN`
   (also `laal / neela / hara`, `🔴 🔵 🟢`, `1 2 3`, Hindi and Telugu words). Live bars show the split.
2. **Race (~25-36 s):** a fresh physics race from `engine/sim_race.py`, with a live tally strip.
   Votes lock 6 s in, to cover stream delay.
3. **Result (6 s):** the winner, how many guessed right, and their names. Each right guess is +1 point
   on the **Top Guessers** leaderboard. The leaderboard is saved and survives restarts.

## Run it once

On any always-on Linux machine (an Oracle Cloud Always Free Ampere VM, an old PC, a Raspberry Pi 4/5, or
Debian inside Termux on a spare phone):

```bash
git clone https://github.com/sniff-yt/Bounce-Bhai-Shorts && cd Bounce-Bhai-Shorts
bash live/install.sh
```

It asks for the same `YT_CLIENT_ID`, `YT_CLIENT_SECRET` and `YT_REFRESH_TOKEN` the Actions secrets already
hold. It then creates the stream and a public broadcast through the API. A stream key is optional. It also
installs a systemd service that starts on boot and restarts within 5 s after any crash or network drop.

```bash
journalctl -u bouncebhai-live -f       # watch it
sudo systemctl restart bouncebhai-live # after git pull
python live/stream.py --test           # offline: writes live/state/test.mp4 with fake chat votes
```

One-time on YouTube: live streaming must be enabled on the channel (Studio → Go live; the first time takes
up to 24 h after phone verification).

## How it stays up

* A **race factory** thread keeps rendering new races (niced, so the encoder always gets the CPU) into a
  rolling library of 40. When a new race isn't ready in time, an older one is replayed, but never one of the
  last 8 played. The stream never waits.
* **In-process encoder** (PyAV, i.e. FFmpeg's own libraries) muxes H.264 + AAC straight to RTMP, paced to the wall clock: no pipes to deadlock.
  If it dies, the process exits and the service restarts it.
* **Chat** comes from `liveChatMessages.streamList`, a gRPC push connection that costs 5 quota units per
  connection instead of 5 units per poll. A REST polling fallback is capped by `LIVE_CHAT_BUDGET`.
* Broadcast check every 5 min. If no live or upcoming broadcast is bound to our stream, it makes a new one
  (for example after YouTube ends one following a long network drop), so the stream comes back by itself.

## Sizing

Rendering is the heavy part (about 2 min of CPU per race on 2 cores). The encoder needs about 1.5 cores for
1080p30.

| Machine | Setting |
|---|---|
| 4 vCPU / 24 GB (Oracle Always Free Ampere) | defaults (1080x1920, 6.8 Mbps) |
| 2 vCPU | `LIVE_HEIGHT=1280`, `LIVE_KBPS=4500` (races replay more often) |

All settings are in `live/.env` (see `live/env.example`).

## Start once, stop from YouTube

- **Stop:** press **END STREAM** in YouTube Studio, or type `!stop` in the live chat from the channel account.
  The streamer notices within ~1 minute, shuts down cleanly and stays off (it writes `live/state/STOPPED`;
  the service only restarts after a crash, never after a YouTube stop).
- **Start again:** server: `rm live/state/STOPPED && sudo systemctl restart bouncebhai-live`.
  GitHub: Actions → **Bounce Bhai LIVE (manual)** → Run workflow.
- `LIVE_MAX_HOURS` stops it automatically after N hours (0 = never).

### Running it from GitHub Actions (occasional)
`.github/workflows/live.yml` is manual only: one click starts one stream, it never re-triggers itself, and it
stops when you end the stream on YouTube or after the hours you pick (max 5.5; GitHub ends any job at 6 h).
GitHub's terms say hosted runners are for building, testing and publishing the project, and ban usage that is a
disproportionate burden, so use this for occasional streams. For a real 24/7 stream use `install.sh` on a server.
