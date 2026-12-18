from __future__ import annotations

from collections.abc import Mapping
from typing import Any
import unittest

from ytb_tg_backup.extension_api import ExtensionSetupContext

from asmr_tg_proxy_router import __version__
from asmr_tg_proxy_router.config import load_proxy_config
from asmr_tg_proxy_router.plugin import ProxyRouterExtension
from asmr_tg_proxy_router.setup import create_configurator


class FakePrompts:
    def __init__(
        self,
        *,
        choices: tuple[str, ...],
        texts: tuple[str, ...] = (),
        secrets: tuple[str, ...] = (),
    ):
        self._choices = iter(choices)
        self._texts = iter(texts)
        self._secrets = iter(secrets)
        self.calls: list[tuple[str, str]] = []

    def choose(
        self,
        message: str,
        choices: Mapping[str, str],
        *,
        default: str,
    ) -> str:
        self.calls.append(("choose", message))
        return next(self._choices)

    def text(self, message: str, *, default: str = "") -> str:
        self.calls.append(("text", message))
        return next(self._texts, default)

    def secret(self, message: str) -> str:
        self.calls.append(("secret", message))
        return next(self._secrets)

    def confirm(self, message: str, *, default: bool = False) -> bool:
        self.calls.append(("confirm", message))
        return default


class ProxyRouterVersionTest(unittest.TestCase):
    def test_distribution_and_runtime_versions_match(self):
        self.assertEqual(__version__, "0.2.1")
        self.assertEqual(ProxyRouterExtension.manifest.version, __version__)


def _context(
    prompts: FakePrompts,
    *,
    existing_config: Mapping[str, Any] | None = None,
    reconfigure: bool = False,
) -> ExtensionSetupContext:
    return ExtensionSetupContext(
        interactive=True,
        reconfigure=reconfigure,
        existing_config=existing_config or {},
        prompts=prompts,
    )


class ProxyRouterSetupTest(unittest.TestCase):
    def test_default_socks5_media_setup_uses_three_questions(self):
        prompts = FakePrompts(
            choices=("socks5", "media"),
        )

        result = create_configurator().configure(_context(prompts))

        self.assertEqual(
            result.config["routes"],
            ["socks5h://127.0.0.1:7891"],
        )
        self.assertEqual(result.config["scopes"]["media.probe"], "proxy")
        self.assertEqual(result.config["scopes"]["media.download"], "proxy")
        self.assertEqual(
            result.config["scopes"]["telegram.control.receive"],
            "direct",
        )
        self.assertEqual(len(prompts.calls), 3)

    def test_static_url_supports_source_and_media_preset(self):
        prompts = FakePrompts(
            choices=("url", "source-media"),
            secrets=("http://127.0.0.1:7890",),
        )

        result = create_configurator().configure(_context(prompts))

        self.assertEqual(
            result.config["static"]["proxy_url"],
            "http://127.0.0.1:7890",
        )
        self.assertEqual(result.config["scopes"]["source.notification"], "proxy")
        self.assertEqual(result.config["scopes"]["media.download"], "proxy")
        self.assertEqual(result.config["scopes"]["telegram.control.send"], "direct")
        self.assertEqual(len(prompts.calls), 3)

    def test_socks_scheme_and_ipv6_brackets_are_preserved(self):
        prompts = FakePrompts(
            choices=("socks5", "media"),
            texts=("socks5://[::1]:7891",),
        )

        result = create_configurator().configure(_context(prompts))

        self.assertEqual(result.config["routes"], ["socks5://[::1]:7891"])

    def test_authenticated_proxy_url_is_read_without_terminal_echo(self):
        proxy_url = "http://user:secret@127.0.0.1:7890"
        prompts = FakePrompts(
            choices=("url", "media"),
            secrets=(proxy_url,),
        )

        result = create_configurator().configure(_context(prompts))

        self.assertEqual(result.config["static"]["proxy_url"], proxy_url)
        self.assertEqual(
            [kind for kind, _message in prompts.calls],
            ["choose", "secret", "choose"],
        )

    def test_subscription_is_secret_and_all_scopes_are_proxied(self):
        subscription = "https://example.test/private-subscription?token=secret"
        prompts = FakePrompts(
            choices=("subscription", "all"),
            secrets=(subscription,),
        )

        result = create_configurator().configure(_context(prompts))

        self.assertEqual(result.config["mihomo"]["subscription_url"], subscription)
        self.assertTrue(
            all(mode == "proxy" for mode in result.config["scopes"].values())
        )
        self.assertEqual(
            [kind for kind, _message in prompts.calls],
            ["choose", "secret", "choose"],
        )

    def test_existing_config_is_returned_without_questions(self):
        existing = {
            "proxy_providers": ["youtube"],
            "routes": ["socks5h://127.0.0.1:7891"],
            "scopes": {"media.download": "proxy"},
        }
        prompts = FakePrompts(choices=())

        result = create_configurator().configure(
            _context(prompts, existing_config=existing)
        )

        self.assertIs(result.config, existing)
        self.assertEqual(prompts.calls, [])

    def test_reconfigure_replaces_existing_config(self):
        prompts = FakePrompts(
            choices=("socks5", "media"),
            texts=("localhost:7999",),
        )

        result = create_configurator().configure(
            _context(
                prompts,
                existing_config={"routes": ["socks5h://127.0.0.1:7891"]},
                reconfigure=True,
            )
        )

        self.assertEqual(result.config["routes"], ["socks5h://localhost:7999"])

    def test_subscription_and_routes_are_redacted_from_dataclass_repr(self):
        subscription = "https://example.test/private-subscription?token=secret"
        proxy_url = "http://user:password@127.0.0.1:7890"
        config = load_proxy_config(
            {
                "routes": [proxy_url],
                "mihomo": {
                    "enabled": True,
                    "subscription_url": subscription,
                },
            }
        )

        rendered = repr(config)
        self.assertNotIn(proxy_url, rendered)
        self.assertNotIn(subscription, rendered)
        self.assertNotIn("password", rendered)
        self.assertNotIn("token=secret", rendered)


if __name__ == "__main__":
    unittest.main()
