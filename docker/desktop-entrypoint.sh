#!/bin/sh
set -eu
mkdir -p "$HOME/.config" "$HOME/.local/share"
Xvfb :99 -screen 0 1280x800x24 -nolisten tcp &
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
dbus-run-session -- startxfce4 >/tmp/echo-desktop.log 2>&1 &
x11vnc -display :99 -localhost -nopw -forever -shared -rfbport 5900 >/tmp/echo-vnc.log 2>&1 &
websockify --web=/usr/share/novnc 6080 localhost:5900 >/tmp/echo-stream.log 2>&1 &
x11vnc -display :99 -localhost -nopw -forever -shared -viewonly -rfbport 5901 >/tmp/echo-vnc-ro.log 2>&1 &
websockify 6081 localhost:5901 >/tmp/echo-stream-ro.log 2>&1 &
uvicorn loop_sandbox.worker.app:app --host 0.0.0.0 --port 8000 --workers 1 &
upid=$!
wait "$upid"
