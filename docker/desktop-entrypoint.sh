# Desktop-only services started after the shared virtual display is ready.
dbus-run-session -- startxfce4 >/tmp/echo-desktop.log 2>&1 &
x11vnc -display :99 -localhost -nopw -forever -shared -rfbport 5900 >/tmp/echo-vnc.log 2>&1 &
websockify --web=/usr/share/novnc 6080 localhost:5900 >/tmp/echo-stream.log 2>&1 &
x11vnc -display :99 -localhost -nopw -forever -shared -viewonly -rfbport 5901 >/tmp/echo-vnc-ro.log 2>&1 &
websockify 6081 localhost:5901 >/tmp/echo-stream-ro.log 2>&1 &

# Wait for XFCE to place the panels before the first WebView measures its viewport.
# A customized desktop may have no panel, so bound the startup wait.
tries=0
until xdotool search --onlyvisible --class '^xfce4-panel$' >/dev/null 2>&1; do
  tries=$((tries + 1))
  [ "$tries" -lt 30 ] || break
  sleep 0.1
done
