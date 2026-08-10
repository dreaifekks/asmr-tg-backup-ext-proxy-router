from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from ytb_tg_backup.extension_api import (
    ExtensionSetupContext,
    ExtensionSetupManifest,
    ExtensionSetupResult,
)

from .config import SUPPORTED_SCOPES, load_proxy_config


_MEDIA_SCOPES = frozenset({"media.probe", "media.download"})
_SOURCE_SCOPES = frozenset(
    {"origin.resolve", "source.notification", "source.discovery"}
)


class ProxyRouterConfigurator:
    manifest = ExtensionSetupManifest(
        extension_id="dreaife.proxy-router",
        api_level=1,
        config_filename="proxy-router.toml",
    )

    def configure(self, context: ExtensionSetupContext) -> ExtensionSetupResult:
        if context.existing_config and not context.reconfigure:
            return ExtensionSetupResult(config=context.existing_config)

        source = context.prompts.choose(
            "Proxy source",
            {
                "socks5": "SOCKS5 endpoint",
                "url": "HTTP or SOCKS proxy URL",
                "subscription": "Mihomo/Clash subscription",
            },
            default="socks5",
        )
        connection = self._prompt_connection(context, source)
        preset = context.prompts.choose(
            "Use proxy for",
            {
                "media": "Video probing and downloads",
                "source-media": "Notifications, discovery, probing and downloads",
                "all": "All extension-aware network connections",
            },
            default="media",
        )

        config: dict[str, Any] = {
            **connection,
            "scopes": _scopes_for_preset(preset),
            "fail_closed": True,
            "route_failure_cooldown_seconds": 60,
        }
        # Validate the complete mapping before the core writes a private file.
        load_proxy_config(config)
        return ExtensionSetupResult(config=config)

    @staticmethod
    def _prompt_connection(
        context: ExtensionSetupContext,
        source: str,
    ) -> Mapping[str, Any]:
        if source == "socks5":
            endpoint = context.prompts.text(
                "SOCKS5 endpoint",
                default="127.0.0.1:7891",
            )
            return {"routes": [_normalize_socks5_endpoint(endpoint)]}
        if source == "url":
            proxy_url = context.prompts.secret(
                "HTTP or SOCKS proxy URL (hidden; blank uses http://127.0.0.1:7890)",
            ).strip() or "http://127.0.0.1:7890"
            return {"static": {"proxy_url": proxy_url}}
        if source == "subscription":
            subscription_url = context.prompts.secret(
                "Mihomo/Clash subscription URL (hidden)",
            ).strip()
            if not subscription_url:
                raise ValueError("subscription URL must not be empty")
            return {
                "mihomo": {
                    "enabled": True,
                    "subscription_url": subscription_url,
                }
            }
        raise ValueError(f"unsupported proxy source: {source!r}")


def _normalize_socks5_endpoint(value: str) -> str:
    candidate = value.strip() or "127.0.0.1:7891"
    parsed = urlsplit(
        candidate if "://" in candidate else f"socks5h://{candidate}"
    )
    if parsed.scheme.lower() not in {"socks5", "socks5h"}:
        raise ValueError("SOCKS5 endpoint must use socks5:// or socks5h://")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("SOCKS5 endpoint port is invalid") from exc
    if not parsed.hostname or port is None or not 1 <= port <= 65535:
        raise ValueError("SOCKS5 endpoint requires a host and port")
    if parsed.username or parsed.password:
        raise ValueError("use the proxy URL option for authenticated SOCKS5")
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise ValueError(
            "SOCKS5 endpoint must not contain a path, query, or fragment"
        )
    host = parsed.hostname
    if ":" in host:
        host = f"[{host}]"
    return f"{parsed.scheme.lower()}://{host}:{port}"


def _scopes_for_preset(preset: str) -> dict[str, str]:
    if preset == "media":
        proxied = _MEDIA_SCOPES
    elif preset == "source-media":
        proxied = _SOURCE_SCOPES | _MEDIA_SCOPES
    elif preset == "all":
        proxied = SUPPORTED_SCOPES
    else:
        raise ValueError(f"unsupported proxy scope preset: {preset!r}")
    return {
        scope: "proxy" if scope in proxied else "direct"
        for scope in sorted(SUPPORTED_SCOPES)
    }


def create_configurator() -> ProxyRouterConfigurator:
    return ProxyRouterConfigurator()
