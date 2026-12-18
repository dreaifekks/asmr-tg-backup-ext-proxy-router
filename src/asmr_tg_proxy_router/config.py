from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


SUPPORTED_SCOPES = frozenset(
    {
        "origin.resolve",
        "source.notification",
        "source.discovery",
        "media.probe",
        "media.download",
        "telegram.control.receive",
        "telegram.control.send",
        "telegram.delivery.bot_api",
        "telegram.delivery.mtproto",
    }
)


@dataclass(frozen=True)
class MihomoConfig:
    enabled: bool = False
    binary: str = "mihomo"
    subscription_url: str = field(default="", repr=False)
    listen_host: str = "127.0.0.1"
    listen_port: int = 17891
    refresh_seconds: int = 3600
    health_check_seconds: int = 300
    health_check_url: str = "https://www.gstatic.com/generate_204"
    startup_timeout_seconds: int = 20


@dataclass(frozen=True)
class ProxyRouterConfig:
    routes: tuple[str, ...] = field(repr=False)
    scopes: Mapping[str, str]
    fail_closed: bool
    route_failure_cooldown_seconds: int
    mihomo: MihomoConfig
    proxy_providers: frozenset[str] | None = None


def load_proxy_config(raw: Mapping[str, Any]) -> ProxyRouterConfig:
    routes_raw = raw.get("routes", [])
    if not isinstance(routes_raw, list) or not all(
        isinstance(item, str) for item in routes_raw
    ):
        raise ValueError("routes must be an array of HTTP or SOCKS proxy URLs")
    routes = tuple(_validate_proxy_url(item) for item in routes_raw)

    static_raw = raw.get("static", {})
    if static_raw is not None:
        if not isinstance(static_raw, dict):
            raise ValueError("static must be a table")
        single = str(static_raw.get("proxy_url") or "").strip()
        if single:
            routes = (*routes, _validate_proxy_url(single))
        host = str(static_raw.get("socks5_host") or "").strip()
        port_value = static_raw.get("socks5_port")
        if host or port_value is not None:
            if not host:
                host = "127.0.0.1"
            try:
                port = int(port_value)
            except (TypeError, ValueError) as exc:
                raise ValueError("static.socks5_port must be an integer") from exc
            if not 1 <= port <= 65535:
                raise ValueError("static.socks5_port must be between 1 and 65535")
            routes = (*routes, _validate_proxy_url(f"socks5h://{host}:{port}"))

    proxy_providers = None
    if "proxy_providers" in raw:
        providers = raw["proxy_providers"]
        if not isinstance(providers, list) or not providers or not all(
            isinstance(item, str) and item.strip() for item in providers
        ):
            raise ValueError(
                "proxy_providers must be a non-empty array of non-blank provider IDs"
            )
        proxy_providers = frozenset(item.strip().lower() for item in providers)

    scopes_raw = raw.get("scopes", {})
    if not isinstance(scopes_raw, dict):
        raise ValueError("scopes must be a table")
    scopes = {scope: "direct" for scope in SUPPORTED_SCOPES}
    for key, value in scopes_raw.items():
        scope = str(key).strip()
        if scope not in SUPPORTED_SCOPES:
            scope = scope.replace("_", ".")
        if scope not in SUPPORTED_SCOPES:
            raise ValueError(f"unsupported network scope: {key!r}")
        mode = str(value).strip().lower()
        if mode not in {"direct", "inherit", "proxy"}:
            raise ValueError(
                f"scope {key!r} must be 'direct', 'inherit', or 'proxy'"
            )
        scopes[scope] = mode

    mihomo = _load_mihomo(raw.get("mihomo", {}))
    if mihomo.enabled:
        routes = (*routes, f"socks5h://{mihomo.listen_host}:{mihomo.listen_port}")
    if any(mode == "proxy" for mode in scopes.values()) and not routes:
        raise ValueError("at least one route or Mihomo subscription is required")
    return ProxyRouterConfig(
        routes=_deduplicate(routes),
        scopes=scopes,
        fail_closed=_strict_bool(raw.get("fail_closed", True), "fail_closed"),
        route_failure_cooldown_seconds=max(
            1,
            int(raw.get("route_failure_cooldown_seconds", 60)),
        ),
        mihomo=mihomo,
        proxy_providers=proxy_providers,
    )


def _load_mihomo(raw: object) -> MihomoConfig:
    if raw is None:
        return MihomoConfig()
    if not isinstance(raw, dict):
        raise ValueError("mihomo must be a table")
    subscription_url = str(raw.get("subscription_url") or "").strip()
    subscription_env = str(raw.get("subscription_url_env") or "").strip()
    if subscription_env:
        subscription_url = str(os.environ.get(subscription_env) or "").strip()
    enabled = _strict_bool(
        raw.get("enabled", bool(subscription_url)),
        "mihomo.enabled",
    )
    if enabled:
        _validate_subscription_url(subscription_url)
    host = str(raw.get("listen_host", "127.0.0.1")).strip()
    if host not in {"127.0.0.1", "::1", "localhost"}:
        raise ValueError("mihomo.listen_host must be loopback")
    port = int(raw.get("listen_port", 17891))
    if not 1 <= port <= 65535:
        raise ValueError("mihomo.listen_port must be between 1 and 65535")
    return MihomoConfig(
        enabled=enabled,
        binary=str(raw.get("binary", "mihomo")).strip() or "mihomo",
        subscription_url=subscription_url,
        listen_host=host,
        listen_port=port,
        refresh_seconds=max(300, int(raw.get("refresh_seconds", 3600))),
        health_check_seconds=max(30, int(raw.get("health_check_seconds", 300))),
        health_check_url=str(
            raw.get("health_check_url", "https://www.gstatic.com/generate_204")
        ).strip(),
        startup_timeout_seconds=max(
            1,
            int(raw.get("startup_timeout_seconds", 20)),
        ),
    )


def _validate_proxy_url(value: str) -> str:
    candidate = value.strip()
    try:
        parsed = urlsplit(candidate)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("proxy URL is malformed") from exc
    if parsed.scheme.lower() not in {"http", "https", "socks5", "socks5h"}:
        raise ValueError("proxy URL must use http, https, socks5, or socks5h")
    if not parsed.hostname or port is None or not 1 <= port <= 65535:
        raise ValueError("proxy URL requires a host and port")
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise ValueError("proxy URL must not contain a path, query, or fragment")
    return candidate


def _validate_subscription_url(value: str) -> None:
    try:
        parsed = urlsplit(value)
    except ValueError as exc:
        raise ValueError("mihomo subscription URL is malformed") from exc
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise ValueError("mihomo subscription URL must use HTTPS")


def _strict_bool(value: object, label: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{label} must be true or false")
    return value


def _deduplicate(values: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(values))
