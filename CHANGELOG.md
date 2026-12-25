# Changelog

User-visible changes are recorded here. Unreleased entries are not release claims.

## [Unreleased]

### Added

- Echo accepts an optional X-Loop-Time-Zone header for computer creation and
  operations. Desktop clocks and newly opened pages follow the caller's time zone.

- Local and CI publication checks for outgoing credentials, personal email, local
  paths and risky files, with archive and release image safeguards.

- Opt-in Echo persistent shared computers, execution attribution, recoverable
  requests, retained workspace/browser profiles, authenticated desktop takeover
  and read-only desktop previews, preserving disposable HTTP/MCP defaults.

### Changed

- Loop Sandbox now uses Apache License 2.0 for the Python package and declares Apache-2.0 in the API and worker image labels.

- API and worker images use Python 3.15 with compatible Pydantic wheels.

- Echo Desktop supports live resolution changes for both preview and takeover. Viewers can also synchronize XFCE and browser toolbar colors. Rebuild the API and desktop images to enable resizing.

- Echo Desktop adds compact navigation, centered branding, circular window controls,
  closable tabs with site icons, loading and HTTPS indicators, keyboard shortcuts
  and a light/dark toolbar switch. The XFCE top panel hides the workspace switcher.

- The API and worker OpenAPI schemas now document optional `ctx` and `input` fields on validation errors.

- All workers now use WebKitGTK on Xvfb. Only Desktop includes XFCE and remote
  control. Use CSS selectors and synchronous JavaScript expressions. Replace
  the old worker extra with `uv sync --frozen`. Rebuild images and existing Echo
  computers, then sign in again if migrating from Chromium. See [Echo](docs/echo.md).

- Extended `BrowserAction` with multi-tab management, reload, mouse actions,
  JPEG screenshots, and page script evaluation for Loop browser integration.

### Fixed

- WebKit checks the active tab and address before desktop pointer input and screenshots. It rejects changed or obstructed targets and checks field edits. Rebuild existing computers to apply the worker update.

- WebKit opens readable pages without waiting for slow images and preserves
  tabs on navigation timeouts. Echo Desktop reuses viewer asset connections,
  reduces read-only streaming overhead and only delays consecutive resizes.
  Rebuild the API and worker images, including Desktop, to apply these changes.

- Local desktop builds retain the optional Loop icon when a brand directory is
  configured. See [Desktop browser controls](docs/echo.md#desktop-browser-controls).

- Keep the Echo Desktop dock centered at the bottom behind maximized windows
  after resolution changes. Minimize the browser to access the dock.

- Require a human desktop lease for Echo's interactive RFB tunnel, and route
  `mode="watch"` streams to a dedicated read-only (`-viewonly`) x11vnc instance
  while keeping authenticated PNG previews available on `/watch` and `/preview`.
- Clean up new Echo volumes after failed allocation and honor explicit file
  deletion when a failed allocation has no container record.

- Echo preserves sanitized worker exception details when an operation fails.

## [0.1.0] - Initial release

Prepared for publication. Image availability requires the release workflow to pass
and both GHCR packages to allow anonymous pulls.

### Added

- Release-triggered GHCR API/worker publication with native Linux AMD64/ARM64
  integration gates and matching version tags, plus image-only Compose and
  container-based credential setup. Images require a successful maintainer release.
- Public HTTP sandbox lifecycle, files, commands and headless Chromium, plus an
  optional model tool-calling endpoint.
- Session-bound Streamable HTTP MCP at /mcp/ with file editing, background commands,
  polling/cancellation, lazy allocation, reuse and SQLite generation records.
  Recycled workspaces start empty.
- Private credential initialization and atomic token rotation with stable client
  identity and migration from legacy DEMO_API_KEY settings.
- Explicit local authentication bypass with LOOP_SANDBOX_AUTH_DISABLED=1;
  normal deployment defaults to token verification.
- Initial licensing, contributor/security policies, dependency updates, sequential
  integration commands and Python package verification.

### Changed

- Product/distribution names are Loop Sandbox and loop-sandbox; imports use
  loop_sandbox. Sources separate server, runtime, contracts, worker and adapters.
  Compose lives in deploy/ and images in docker/. See the
  [migration guide](docs/architecture/repository.md) for current paths.

### Limitations

- Single-user service with Docker socket authority; not hostile multi-tenant
  isolation. Public authentication uses one token principal, without OAuth.
- Workspaces are disposable; files and processes are lost on recycling or API
  restart. MCP clients must supply a stable session header and enforce remote
  execution boundaries.
- Core workers require a Linux Docker Engine or VM. Native credential setup uses
  POSIX locking; Windows uses WSL2. Real model and Azure deployment checks remain
  unvalidated.
