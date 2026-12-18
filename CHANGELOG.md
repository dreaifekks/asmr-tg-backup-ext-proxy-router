# Changelog

## 0.2.1 - 2026-12-18

- Add optional `proxy_providers` for proxy scopes. Unlisted or missing providers
  inherit the environment without using the proxy pool. Omit the list to keep
  scope-only routing.

## 0.2.0 - 2026-08-10

- Add a separate setup entry point used by the core's one-command trusted
  extension flow, with SOCKS5, HTTP/SOCKS URL, and hidden Mihomo subscription
  choices plus media, source-and-media, and all-scope presets.
- Redact routes and subscription URLs from configuration representations and
  preserve the literal `telegram.delivery.bot_api` scope name.

## 0.1.0 - 2026-08-09

- Add opt-in, per-scope direct, inherited, or proxy routing.
- Support static HTTP, SOCKS5, and SOCKS5h endpoints with retry-time rotation.
- Add a locally managed Mihomo backend for private Clash-compatible
  subscriptions, health checks, and automatic node selection.
- Preserve operation boundaries for HTTP requests, yt-dlp processes, Bot API
  uploads, and MTProto connections; force loopback Bot API traffic direct.
