from __future__ import annotations

from ytb_tg_backup.extension_api import (
    ExtensionContext,
    ExtensionManifest,
    ExtensionRegistrar,
)

from .config import load_proxy_config
from .mihomo import MihomoGateway
from .policy import RoutePoolPolicy, RouteUnavailable
from .transport import ProxyHttpTransport


class ProxyRouterExtension:
    manifest = ExtensionManifest(
        id="dreaife.proxy-router",
        version="0.1.0",
        api_level=1,
        capabilities=frozenset({"connection-policy", "http-transport"}),
    )

    def __init__(self):
        self.policy: RoutePoolPolicy | None = None
        self.gateway: MihomoGateway | None = None
        self._proxy_required = False
        self._fail_closed = True

    def register(
        self,
        registrar: ExtensionRegistrar,
        context: ExtensionContext,
    ) -> None:
        config = load_proxy_config(context.config)
        self._proxy_required = any(
            mode == "proxy" for mode in config.scopes.values()
        )
        self._fail_closed = config.fail_closed
        self.policy = RoutePoolPolicy(config)
        self.gateway = MihomoGateway(config.mihomo, context.data_dir / "mihomo")
        registrar.set_connection_policy(lambda _runtime: self._policy())
        registrar.set_http_transport(lambda _runtime: ProxyHttpTransport())

    def start(self) -> None:
        if self.gateway is not None:
            self.gateway.start()
        if self.policy is not None and self._proxy_required:
            health = self.policy.check_local_endpoints()
            if self._fail_closed and not any(health.values()):
                if self.gateway is not None:
                    self.gateway.stop()
                raise RouteUnavailable(
                    "all configured proxy endpoints are unavailable"
                )

    def stop(self) -> None:
        if self.gateway is not None:
            self.gateway.stop()

    def _policy(self) -> RoutePoolPolicy:
        if self.policy is None:
            raise RuntimeError("proxy extension was not registered")
        return self.policy


def create_extension() -> ProxyRouterExtension:
    return ProxyRouterExtension()
