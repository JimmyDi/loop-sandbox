#!/bin/sh
set -eu
mkdir -p "$HOME/.config" "$HOME/.local/share"
geometry=1280x800
if [ "${ECHO_DESKTOP:-0}" = 1 ]; then geometry=1920x1920; fi
Xvfb :99 -screen 0 "${geometry}x24" -nolisten tcp -noreset &
xpid=$!
upid=""
shutdown() {
  if [ -n "$upid" ]; then
    kill -TERM "$upid" 2>/dev/null || true
    wait "$upid" 2>/dev/null || true
  fi
  kill "$xpid" 2>/dev/null || true
}
trap shutdown INT TERM
trap 'kill "$xpid" 2>/dev/null || true' EXIT
i=0
until xdotool getdisplaygeometry >/dev/null 2>&1; do
  i=$((i + 1))
  [ "$i" -lt 100 ] || exit 1
  sleep 0.1
done
if [ "${ECHO_DESKTOP:-0}" = 1 ]; then
  . /usr/local/bin/echo-desktop
fi
uvicorn loop_sandbox.worker.app:app --host 0.0.0.0 --port 8000 --workers 1 &
upid=$!
wait "$upid"
