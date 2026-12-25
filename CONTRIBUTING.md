# Contributing

Use Python 3.12+, uv, Docker Engine and Compose v2. Native development and credential
setup support Linux and macOS. On Windows use WSL2 with a Linux checkout and reachable
Linux Docker Engine; the CLI uses POSIX file locking.

## Setup and checks

Run from the repository root:

~~~bash
make install
make setup
make check
make package
make build
make up
make integration
make down
~~~

make check is offline: lint, formatting, unit tests, architecture, HTTP snapshots
and content checks. Run affected tests first for focused edits, then static checks.
Use make specs for intentional API changes; never edit snapshots manually.

make integration runs HTTP/WebKitGTK, MCP, token rotation and lifecycle sequentially.
Use a dedicated authenticated deployment with no active user sessions. Rotation
changes the token temporarily and restores it in finally. Lifecycle consumes all
capacity and hard-restarts the controller. Never run live checks concurrently or
against another person's deployment. make agent additionally needs a model key
and may incur provider charges.

## Ownership and records

Read [AGENTS.md](AGENTS.md) and [architecture](docs/architecture/repository.md).
Keep controller, runtime, contracts, workers and adapters in their owning layers.
Keep repository text in English and preserve existing edits. Core HTTP/MCP changes
need not change the optional model adapter. Update AGENTS.md for every change set
and feature docs when behavior changes.

[CHANGELOG.md](CHANGELOG.md) records user-visible changes under one Unreleased
section. Refine related entries instead of recording each edit. Use Added, Changed,
Fixed, Removed and Breaking Changes as applicable; explain breaking migrations.
Pure documentation, formatting and tests need no entry unless usage changes.

## Pull requests and sensitive data

Use Conventional Commits titles and describe behavior, validation and limits in
the PR template. Before pushing or uploading, review the final outgoing files,
commit history, filenames, PR text and attachments using the
[publication checklist](AGENTS.md#sensitive-data-before-publication).
Contributions use the [Apache License 2.0](LICENSE); dependencies retain theirs.

Use a public handle and GitHub noreply email for both Author and Committer.
Configure the repository-local identity and enable the versioned hook once per
clone. If a hooks directory is already configured, chain the existing pre-push
hook to the scanner instead of overriding it. Replace the example identity below.


```bash
git config --local user.name PUBLIC_HANDLE
git config --local user.email PUBLIC_HANDLE@users.noreply.github.com
git config --local core.hooksPath .githooks
```

The scanner uses Python 3.12+ and Gitleaks 8.24.2. Install Gitleaks locally or
set `SANDBOX_GITLEAKS_DOCKER=1` to use the pinned, network-isolated container.
Use a complete clone and refresh remote-tracking refs before pushing new refs.
To check the full outgoing range explicitly, substitute full Git object IDs.

```bash
make check-sensitive BASE_SHA=BASE_SHA HEAD_SHA=HEAD_SHA
```

The scan checks each outgoing commit for newly introduced common credential
patterns, personal email addresses, local home paths and risky tracked paths.
It checks commit messages and metadata, and the hook checks outgoing tag
annotations. Credentials matched only in removed lines are reported separately
so cleanup can proceed. Review the target history and credential remediation.
Reports contain categories and commit IDs. GitHub CI repeats range checks after
source transfer. Keep Push Protection enabled and require the Sensitive data
status check on protected branches where available.

The scanner covers common patterns in text. Review real names, street addresses,
private endpoints, image pixels and metadata, binary contents, and archives or
attachments separately. Use [SECURITY.md](SECURITY.md) for private vulnerability
reports. Runtime and generated directories belong outside publication material.

## Dependencies and releases

Renovate proposes reviewed updates and weekly lockfile maintenance. Maintainers
must install/enable Renovate; configuration alone does not activate the bot.
Updates do not auto-merge. Update pyproject.toml and uv.lock together, then verify
affected tests, images and packages. Review Docker system packages separately.

Before release, confirm a version, finalize changelog/migrations, run make check,
make package and dedicated make integration. Validate release images and supported
architectures. Package checks cover private archive member paths, license, metadata, CLI and
imports outside the checkout. Release CI verifies the Docker context and scans
image configuration and application files across layers before the first upload. Publishing, creating tags and enabling GitHub private vulnerability
reporting are separate maintainer actions; these commands publish nothing.
See [container releases](docs/releases.md) for GHCR gates, package visibility and
image-only installation. Pull-request CI exercises that Compose configuration
using locally built images and never publishes packages.
