#!/bin/sh
# Always use isolated test containers. The browser test terminates its own GTK process.
set -eu
container=''
cleanup() {
  if [ -n "$container" ]; then
    docker rm -f "$container" >/dev/null
    container=''
  fi
}
trap cleanup EXIT
trap 'exit 1' INT TERM

check_browser() {
  image=$1
  shift
  if [ -n "${BROWSER_SCRIPT:-}" ]; then
    set -- "$@" -v "$BROWSER_SCRIPT:/browser_use.js:ro"
  fi
  container=$(docker run -d --init --network none --read-only --cap-drop ALL \
    --security-opt no-new-privileges:true --tmpfs /tmp:rw,nosuid,nodev,size=256m \
    --tmpfs /workspace:rw,mode=1777 -v "$PWD/tests/integration:/checks:ro" \
    -e WORKER_TOKEN=synthetic "$@" "$image")
  if [ -n "${BROWSER_SCRIPT:-}" ]; then
    docker exec "$container" python /checks/webkit.py /browser_use.js
  else
    docker exec "$container" python /checks/webkit.py
  fi
  cleanup
}

worker=${WORKER_IMAGE:-loop-sandbox-worker:local}
desktop=${DESKTOP_IMAGE:-loop-sandbox-desktop:local}
check_browser "$worker"
set -- -e ECHO_WORKER=1 -e HOME=/home/worker --tmpfs /home/worker:rw,uid=1000,gid=1000
check_browser "$worker" "$@"
check_browser "$desktop" "$@" --shm-size 1g
