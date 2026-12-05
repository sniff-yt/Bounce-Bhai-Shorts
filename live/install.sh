#!/usr/bin/env bash
# Bounce Bhai Live: one-time setup on any always-on Linux box (Ubuntu/Debian VM, old PC, Raspberry Pi 4/5,
# or Debian inside Termux via proot-distro). After this it runs forever: starts on boot, restarts on any crash.
#
#   git clone https://github.com/sniff-yt/Bounce-Bhai-Shorts && cd Bounce-Bhai-Shorts && bash live/install.sh
#
# It asks for the same 3 YouTube secrets the GitHub workflow uses (YT_CLIENT_ID / YT_CLIENT_SECRET /
# YT_REFRESH_TOKEN). With those it creates the stream + public broadcast itself; a stream key is optional.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
SUDO=""; [ "$(id -u)" = 0 ] || SUDO="sudo"

echo "==> System packages"
$SUDO apt-get update -qq
$SUDO apt-get install -y -qq --no-install-recommends python3 python3-venv python3-pip ffmpeg git \
  fonts-dejavu-core libgl1 libegl1 libfontconfig1 libx11-6 >/dev/null

echo "==> Python env"
python3 -m venv "$ROOT/.venv"
"$ROOT/.venv/bin/pip" install -q --upgrade pip
"$ROOT/.venv/bin/pip" install -q -r "$ROOT/requirements.txt" -r "$ROOT/live/requirements.txt"
mkdir -p "$ROOT/live/gen"
"$ROOT/.venv/bin/python" -m grpc_tools.protoc -I"$ROOT/live" --python_out="$ROOT/live/gen" \
  --grpc_python_out="$ROOT/live/gen" "$ROOT/live/stream_list.proto"

ENV="$ROOT/live/.env"
if [ ! -f "$ENV" ]; then
  echo "==> YouTube secrets (same values as the GitHub Actions secrets; input is hidden)"
  read -r -p  "YT_CLIENT_ID: " CID
  read -r -s -p "YT_CLIENT_SECRET: " CSEC; echo
  read -r -s -p "YT_REFRESH_TOKEN: " RTOK; echo
  read -r -s -p "YT_STREAM_KEY (optional, Enter = create one automatically): " SKEY; echo
  umask 077
  CID="$CID" CSEC="$CSEC" RTOK="$RTOK" SKEY="$SKEY" python3 - "$ROOT/live/env.example" "$ENV" <<'PY'
import os, sys
vals = {"YT_CLIENT_ID": os.environ["CID"], "YT_CLIENT_SECRET": os.environ["CSEC"],
        "YT_REFRESH_TOKEN": os.environ["RTOK"], "YT_STREAM_KEY": os.environ["SKEY"]}
out = []
for line in open(sys.argv[1], encoding="utf-8"):
    k = line.split("=", 1)[0]
    out.append(f"{k}={vals[k]}\n" if k in vals else line)
open(sys.argv[2], "w", encoding="utf-8").writelines(out)
PY
fi

rm -f "$ROOT/live/state/STOPPED"
echo "==> Rendering the first race (takes a few minutes on a small server)"
( cd "$ROOT" && timeout 1200 "$ROOT/.venv/bin/python" -c "
import sys; sys.path.insert(0, 'live'); import stream
p = stream.Factory().render_one(); print('first race:', p)" ) || echo "(first render will retry inside the service)"

if command -v systemctl >/dev/null && [ -d /run/systemd/system ]; then
  echo "==> Installing the always-on service"
  $SUDO tee /etc/systemd/system/bouncebhai-live.service >/dev/null <<EOF
[Unit]
Description=Bounce Bhai 24/7 live race stream
After=network-online.target
Wants=network-online.target

[Service]
User=$(id -un)
WorkingDirectory=$ROOT
ExecStart=$ROOT/.venv/bin/python $ROOT/live/stream.py
Restart=on-failure
RestartSec=5
Nice=-5
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF
  $SUDO systemctl daemon-reload
  $SUDO systemctl enable --now bouncebhai-live
  echo
  echo "LIVE. Logs: journalctl -u bouncebhai-live -f"
  echo "Stop: press END STREAM in YouTube Studio (or type !stop in chat). Start again: rm live/state/STOPPED; sudo systemctl restart bouncebhai-live"
else
  echo "==> No systemd (Termux/proot): starting a self-restarting loop in the background"
  cat > "$ROOT/live/run_forever.sh" <<EOF
#!/usr/bin/env bash
cd "$ROOT"
while true; do "$ROOT/.venv/bin/python" live/stream.py >> live/state/live.log 2>&1 && break; sleep 5; done   # exit 0 = stopped from YouTube
EOF
  chmod +x "$ROOT/live/run_forever.sh"; mkdir -p "$ROOT/live/state"
  nohup "$ROOT/live/run_forever.sh" >/dev/null 2>&1 &
  echo "LIVE. Logs: tail -f live/state/live.log   (on a phone: keep Termux open with termux-wake-lock)"
fi
