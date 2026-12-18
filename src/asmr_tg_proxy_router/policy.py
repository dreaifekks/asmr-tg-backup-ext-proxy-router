from __future__ import annotations

from dataclasses import dataclass
import hashlib
import socket
import threading
import time
from urllib.parse import urlsplit

from ytb_tg_backup.extension_api import (
    ConnectionPolicy,
    RouteLease,
    RouteOutcome,
    RouteRequest,
)

from .config import ProxyRouterConfig


class RouteUnavailable(RuntimeError):
    pass


@dataclass
class _RouteState:
    url: str
    route_id: str
    failure_count: int = 0
    unavailable_until: float = 0


class RoutePoolPolicy(ConnectionPolicy):
    def __init__(self, config: ProxyRouterConfig):
        self.config = config
        self._routes = [
            _RouteState(url=url, route_id=_route_id(url, index))
            for index, url in enumerate(config.routes, start=1)
        ]
        self._lock = threading.Lock()
        self._cursor = 0

    def acquire(self, request: RouteRequest) -> RouteLease:
        mode = self.config.scopes.get(request.scope, "direct")
        if mode == "direct":
            return RouteLease(route_id="direct", mode="direct")
        providers = self.config.proxy_providers
        if mode == "inherit" or (
            providers is not None
            and (request.provider or "").strip().lower() not in providers
        ):
            return RouteLease(route_id="environment", mode="inherit")
        now = time.monotonic()
        with self._lock:
            compatible = [
                route for route in self._routes if _route_supports(route, request)
            ]
            available = [
                route for route in compatible if route.unavailable_until <= now
            ]
            if not available:
                if self.config.fail_closed:
                    reason = (
                        "no configured proxy route supports features "
                        + ", ".join(sorted(request.features))
                        if request.features and not compatible
                        else f"no proxy route is available for scope {request.scope}"
                    )
                    raise RouteUnavailable(
                        reason
                    )
                return RouteLease(route_id="direct-fallback", mode="direct")
            available.sort(key=lambda route: (route.failure_count, route.route_id))
            best_failure_count = available[0].failure_count
            candidates = [
                route for route in available if route.failure_count == best_failure_count
            ]
            route = candidates[self._cursor % len(candidates)]
            self._cursor += 1
            return RouteLease(
                route_id=route.route_id,
                mode="proxy",
                proxy_url=route.url,
            )

    def report(
        self,
        request: RouteRequest,
        lease: RouteLease,
        outcome: RouteOutcome,
    ) -> None:
        if lease.mode != "proxy":
            return
        with self._lock:
            state = next(
                (item for item in self._routes if item.route_id == lease.route_id),
                None,
            )
            if state is None:
                return
            if outcome.success:
                state.failure_count = max(0, state.failure_count - 1)
                state.unavailable_until = 0
                return
            state.failure_count += 1
            state.unavailable_until = (
                time.monotonic() + self.config.route_failure_cooldown_seconds
            )

    def check_local_endpoints(self, timeout_seconds: float = 1.5) -> dict[str, bool]:
        results: dict[str, bool] = {}
        for route in self._routes:
            parsed = urlsplit(route.url)
            try:
                with socket.create_connection(
                    (parsed.hostname or "", parsed.port or 0),
                    timeout=timeout_seconds,
                ):
                    healthy = True
            except OSError:
                healthy = False
            results[route.route_id] = healthy
            if not healthy:
                with self._lock:
                    route.failure_count += 1
                    route.unavailable_until = (
                        time.monotonic()
                        + self.config.route_failure_cooldown_seconds
                    )
        return results


def _route_id(url: str, index: int) -> str:
    parsed = urlsplit(url)
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:8]
    return f"{parsed.scheme.lower()}-{index}-{digest}"


def _route_supports(route: _RouteState, request: RouteRequest) -> bool:
    scheme = urlsplit(route.url).scheme.lower()
    if "websocket" in request.features and not scheme.startswith("socks"):
        return False
    return True
