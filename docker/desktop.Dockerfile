FROM loop-sandbox-worker:local
USER root
RUN mkdir -p /workspace && chown worker:worker /workspace
RUN apt-get update && apt-get install -y --no-install-recommends xvfb xfce4 x11vnc novnc websockify xdotool scrot dbus-x11 && rm -rf /var/lib/apt/lists/*
COPY docker/desktop-entrypoint.sh /usr/local/bin/echo-desktop
RUN chmod 755 /usr/local/bin/echo-desktop
ENV ECHO_DESKTOP=1 DISPLAY=:99 HOME=/home/worker
USER worker
CMD ["/usr/local/bin/echo-desktop"]
