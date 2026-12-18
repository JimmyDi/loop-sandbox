# Echo persistent computers

Echo is opt-in. Existing /sandboxes HTTP routes and /mcp/ keep disposable defaults.
The optional model endpoint remains available for legacy sandboxes. Echo runs no
model inside its computer: a trusted host supplies Agent and conversation identity.

## Setup

Build the existing worker and additional desktop image with make desktop, then
build/start the API normally. DESKTOP_IMAGE selects the desktop image independently
of WORKER_IMAGE. The image is currently built locally, not published by the release
workflow. Use one API worker and retain the controller data volume.

## Lifecycle

After upgrading the worker and desktop images, stop and rebuild an existing computer to apply input checks. A restart alone keeps its old image. When a tab, address or control changes during an interaction, inspect the current page and verify the outcome before deciding what to do next. An edit error can occur after a field changed.

| HTTP operation | Behavior |
|---|---|
| POST /echo/computers | Body: request_id, desktop (default true), idle_seconds (60–86400, default 900) |
| GET /echo/computers | List computers owned by the authenticated principal |
| GET /echo/computers/{sid} | State, generation, desktop and idle timeout |
| POST /echo/computers/{sid}/stop | Stop without deleting files; active jobs/control reject unless force=true |
| POST /echo/computers/{sid}/start | Start retained container; increment generation only after an actual start |
| POST /echo/computers/{sid}/rebuild | Requires stopped/error; replace container and retain workspace/home volumes |
| DELETE /echo/computers/{sid} | Remove computer, retaining files by default; delete_files=true removes volumes |

Workspace and worker home use dedicated named volumes. Controller restart retains
Echo containers and reconciles their actual state; it still sweeps legacy temporary
containers. Idle reaping stops Echo computers instead of deleting them. Active
commands and desktop leases prevent idle stop. There is no hard maximum age.
Stop/start retains files and browser profile, not process memory or open-page state.
A missing container is an error, never an implicit empty replacement.

Create request IDs are durable per owner. Reusing one with changed configuration
rejects. Failed allocation is not automatically repeated; inspect, destroy and
create with a new request ID. Retained volumes of destroyed computers require
explicit operator cleanup; they cannot yet be imported into a different computer.

## Caller time zone

On POST /echo/computers and POST /echo/computers/{sid}/operations the optional
X-Loop-Time-Zone header accepts an IANA name such as Europe/Paris. Unknown zones
return 422. New computers inherit the supplied zone or fall back to the service
TZ. Rebuilds retain the creation zone. A retry with the same request ID reuses
the previous result even if the caller has moved.

On a reused computer, browser, desktop and exec operations with this header set
the XFCE clock and the zone for subsequent worker processes. The most recent
setting is shared until the worker restarts or another caller supplies a zone.
Existing processes and tabs keep their original time zone. On the next browser
open across zones, WebKit creates a new tab sharing the profile and leaves the
previous page intact. Upgrade the API and worker images together and rebuild
retained workers for live updates.

## Shared bindings and execution

PUT /echo/computers/{sid}/bindings accepts conversation_id. Several conversations
can bind the same computer; one conversation has one binding per owner. DELETE
/echo/computers/{sid}/bindings/{conversation_id} removes access routing.
The trusted Loop host must enforce Agent membership and user permissions before
calling these APIs. Agent IDs are attribution, not separate authenticated users.

POST /echo/computers/{sid}/operations accepts:

~~~json
{
  "request_id": "request-1",
  "generation": 1,
  "actor": {
    "conversation_id": "chat-1",
    "agent_id": "researcher",
    "execution_id": "execution-1"
  },
  "name": "exec",
  "arguments": {"command": "printf hello", "timeout": 300}
}
~~~

Names: exec, get_process, cancel_process, read_file, write_file, edit_file,
list_files, upload_file, browser, desktop. File and process arguments match the
legacy MCP contract. list_files accepts optional path and at most 1000 entries.
Upload accepts path and base64, at most 20 MB decoded. Download uses authenticated
GET /echo/computers/{sid}/download?conversation_id=chat-1&path=report.pdf, at most
20 MB. File tools stay inside /workspace. Shell is trusted arbitrary worker code
and can access the worker home, profile and operation journal.

Dispatch is journaled on controller and worker before execution. Same request ID
and payload returns its original outcome; different payload rejects. Query
GET /echo/computers/{sid}/operations/{request_id} after transport failure. Status
is succeeded, failed, running or unknown. Unknown never authorizes automatic
redispatch, and guarantees are not exactly-once external side effects.

A succeeded exec operation means the process was started, not that it finished.
Poll get_process with its process_id and output cursor; cancel_process kills its
process group. Commands run for at most 1800 seconds. Process IDs include a worker
boot ID. Process output is not restored after worker stop/rebuild, and completed
process records are evicted at capacity without recycling the computer.

## Desktop ownership and takeover

POST /echo/computers/{sid}/lease accepts holder, kind (agent/human), seconds
(10–600). Renew using the same holder/kind before expiry. A different controller
must wait for explicit DELETE /echo/computers/{sid}/lease/{lease_id} or expiry.
Agent holder must equal execution_id. Pass returned lease_id with browser/desktop
operations. Reboot and controller restart revoke all leases.

Desktop actions include screenshot, click, type, keypress, scroll and resize.
The shared display starts at 1280 × 800. To change the resolution without restarting
the browser, send a desktop operation with arguments
`{"action":"resize","width":960,"height":1254}`. Supply integer widths from 800 to
1920 and heights from 480 to 1920. Only resize accepts either an agent or a human
lease matching the execution ID. Both preview and takeover follow the new size.
Rebuild the API and desktop images and launch an updated desktop worker to enable it.

The optional resize argument `theme` accepts `light` or `dark`. It changes XFCE and
browser controls even when the resolution stays the same. The appearance is
shared across viewers. Omitting the argument preserves the current theme.

After resizing, take a new screenshot before sending input.
Input requires the latest screenshot_id; each input consumes it. Handoff and
browser actions invalidate it. On desktop computers the first browser operation opens a
WebKitGTK window on the Xvfb desktop. The same tabs are available for human takeover through
noVNC. Closing the viewer leaves the browser running while the computer is active.
The existing idle stop policy still applies. Shell can also manipulate the GUI;
the host must coordinate shell commands with desktop ownership. The lease does
not restrict shell access.

### Desktop browser controls

The header shows the Loop wordmark and native window controls. Standalone builds
omit the artwork. For authorized local Loop development, point the ignored
local link at the approved brand directory once. Each subsequent build adds the
unchanged 24 px icon and its usage policy to the local image.

```sh
ln -s "$LOOP_BRAND_DIR" .loop-sandbox/desktop-brand
make desktop
```

Use an absolute directory containing png/loop-icon-24.png and BRAND-ASSETS.md.
You can also pass LOOP_BRAND_DIR directly to make for a single build. An explicit
empty value disables the artwork. The base image remains unbranded. Rebuild
existing desktop computers to use the updated image. Do not distribute a branded
image without the required permission.

The XFCE dock stays at the bottom center of the desktop behind application
windows. A maximized browser uses the space down to the bottom edge. Minimize
it to access the dock. Rebuild existing desktop computers with the updated
image to apply the panel settings on startup.

Use the arrow buttons for history and the reload button to refresh or stop a load.
The address field shows loading progress and a lock for a verified HTTPS connection.
Each tab shows a title, a site icon when available and a close button. The moon or
sun toggles the browser controls for this process. It leaves page colors unchanged.

Use Ctrl+L to edit the address, Ctrl+T for a new tab, Ctrl+W to close the current
tab and Ctrl+R to reload. The desktop toolbar is outside the page screenshot.

### Browser compatibility

Run `make desktop` to build both images. Both modes use WebKitGTK on Xvfb.
Non-desktop computers provide a 1280 × 800 page without a window manager, VNC
or viewer. Only desktop computers support human takeover.
Stop and rebuild an existing computer to adopt the new image. Starting a retained
container alone keeps its old image. Rebuild preserves the home volume. WebKitGTK
stores website data and persistent cookies under `~/.echo/webkit`. It leaves the
Chromium profile untouched. Sign in again when switching engines.

Both modes use the existing browser request and response fields. The worker
sends serialized requests over private pipes to a GTK process. JavaScript runs in
the active WebView. Use synchronous expressions returning JSON-compatible values
for `evaluate` and CSS selectors for `click` and `fill`. Playwright-specific selector
syntax is unavailable. Screenshots capture the visible web page. Mouse coordinates
are relative to that page. The worker maps them to desktop input with xdotool.
Open and reload return once the committed document is readable, even while
images are loading. A navigation deadline returns an error and keeps the tabs
available for inspection. An optional tab_id on evaluate checks the active tab
before running the script. Desktop resize pacing applies between consecutive
mode changes. Read-only viewing uses a slower polling interval than takeover.
A crashed or unresponsive browser process can lose its tabs. The next operation starts
a fresh window without automatically replaying interrupted actions. The browser
works without a connected viewer in both modes.

### Watching and taking control

For read-only watching, POST /echo/computers/{sid}/desktop-session without a
lease_id, then open /echo/computers/{sid}/watch in the same browser. The page
refreshes authenticated PNG previews once per second without claiming control or
invalidating Agent screenshots. GET /echo/computers/{sid}/preview also accepts
owner bearer authentication. For live read-only noVNC streaming, connect to
/echo/computers/{sid}/desktop-stream with mode="watch" in the first JSON frame;
the server bridges to a dedicated view-only x11vnc instance without claiming a
lease. Interactive RFB control requires a human lease.

For human takeover acquire a human lease, POST
/echo/computers/{sid}/desktop-session?lease_id=... using the owner token, then open
/echo/computers/{sid}/viewer in the same browser. The session sets a ten-minute
HttpOnly SameSite cookie scoped to that computer. HTTPS sets Secure. Desktop
WebSocket and assets remain authenticated; workers publish no host ports.
Release before handing control back and take a new screenshot.

The viewer uses noVNC. Programmatic WebSocket clients may instead send token and
lease_id in the first JSON frame, followed by binary RFB frames. Never place bearer
credentials in URLs. A full-access desktop includes clipboard and shared sign-ins.

## Echo MCP

/echo-mcp/ is separate from /mcp/. Supply Authorization and host-owned headers:
Echo-Sandbox-Id, Echo-Conversation-Id, Echo-Agent-Id, Echo-Execution-Id, plus
Echo-Lease-Id for desktop/browser operations. Establish a connection scoped to the
execution; do not mutate one globally shared connection's identity.

computer_operation accepts request_id, generation, name and arguments.
operation_status queries a request. Screenshot output is native MCP image content
plus metadata, without base64 duplicated in text. Lifecycle/binding/lease management
is host-only HTTP, never a model tool. Loop's generic MCP configuration does not
currently inject these per-execution headers automatically.

## Limits and validation

Single-owner personal deployment, not multi-tenant isolation. Four Echo computers
maximum, separate from the legacy capacity. Default network remains offline;
ALLOW_EGRESS=1 is unrestricted networking, without cloud-metadata/domain filtering.
Do not expose authentication bypass remotely. Controller has Docker authority;
worker-local execution can inspect its own transport token. Durable journals and
volumes need backup and operator retention; storage quotas are not yet enforced.

Unit tests cover deduplication, query-only recovery, binding rejection, generation,
lifecycle retention and input ownership. Live Docker desktop checks are separate;
see [validation](validation.md). Source: server/echo_lifecycle.py,
server/echo_operations.py, worker/echo_operations.py and worker/desktop.py under
src/loop_sandbox. See also [MCP](mcp.md) and [security](../SECURITY.md).
