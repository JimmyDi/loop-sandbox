FROM loop-sandbox-worker:local
USER root
RUN mkdir -p /workspace && chown worker:worker /workspace
RUN apt-get update && apt-get install -y --no-install-recommends \
    adwaita-icon-theme librsvg2-common x11-xserver-utils xfce4 x11vnc novnc websockify scrot dbus-x11 \
    && rm -rf /var/lib/apt/lists/*
COPY docker/desktop-entrypoint.sh /usr/local/bin/echo-desktop
ENV ECHO_DESKTOP=1 HOME=/home/worker
USER worker
