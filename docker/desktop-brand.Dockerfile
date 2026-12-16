# Optional local development layer. Use an authorized brand directory as context.
ARG DESKTOP_BASE=loop-sandbox-desktop:local
FROM ${DESKTOP_BASE}
COPY png/loop-icon-24.png BRAND-ASSETS.md /usr/local/share/loop/
