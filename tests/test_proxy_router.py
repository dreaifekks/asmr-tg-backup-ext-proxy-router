from __future__ import annotations

import tempfile
from pathlib import Path
import unittest
from unittest import mock

from ytb_tg_backup.extension_api import RouteOutcome, RouteRequest

from asmr_tg_proxy_router.config import load_proxy_config
from asmr_tg_proxy_router.mihomo import MihomoGateway
from asmr_tg_proxy_router.plugin import ProxyRouterExtension
from asmr_tg_proxy_router.policy import RoutePoolPolicy, RouteUnavailable


class ProxyConfigTest(unittest.TestCase):
    def test_scope_names_with_underscores_are_not_rewritten(self):
        config = load_proxy_config(
            {
                "routes": ["socks5h://127.0.0.1:7891"],
                "scopes": {
                    "telegram.delivery.bot_api": "proxy",
                    "telegram.delivery.mtproto": "proxy",
                },
            }
        )

        self.assertEqual(config.scopes["telegram.delivery.bot_api"], "proxy")
        self.assertEqual(config.scopes["telegram.delivery.mtproto"], "proxy")

    def test_static_socks_port_and_independent_scopes(self):
        config = load_proxy_config(
            {
                "static": {"socks5_host": "127.0.0.1", "socks5_port": 7891},
                "scopes": {
                    "media.download": "proxy",
                    "telegram.control.receive": "direct",
                },
            }
        )

        self.assertEqual(config.routes, ("socks5h://127.0.0.1:7891",))
        self.assertEqual(config.scopes["media.download"], "proxy")
        self.assertEqual(config.scopes["media.probe"], "direct")
        self.assertEqual(config.scopes["telegram.control.receive"], "direct")

    def test_proxy_providers_requires_a_nonempty_list_of_nonblank_strings(self):
        invalid: tuple[object, ...] = (
            None, "youtube", False, {}, [], [""], ["  "], ["youtube", 1]
        )
        for value in invalid:
            with self.subTest(value=value), self.assertRaisesRegex(
                ValueError, "proxy_providers"
            ):
                load_proxy_config({"proxy_providers": value})

    def test_proxy_scope_requires_a_route(self):
        with self.assertRaisesRegex(ValueError, "at least one route"):
            load_proxy_config({"scopes": {"media.download": "proxy"}})

    def test_subscription_url_must_be_https(self):
        with self.assertRaisesRegex(ValueError, "must use HTTPS"):
            load_proxy_config(
                {
                    "mihomo": {
                        "enabled": True,
                        "subscription_url": "http://example.test/subscription",
                    }
                }
            )


class RoutePoolPolicyTest(unittest.TestCase):
    def test_proxy_providers_limit_source_and_media_scopes(self):
        scopes = {
            "origin.resolve": "proxy",
            "source.notification": "proxy",
            "source.discovery": "proxy",
            "media.probe": "proxy",
            "media.download": "proxy",
        }
        endpoint = "socks5h://127.0.0.1:7891"
        config = load_proxy_config(
            {"routes": [endpoint], "scopes": scopes, "proxy_providers": ["youtube"]}
        )
        policy = RoutePoolPolicy(config)

        for scope in scopes:
            with self.subTest(scope=scope):
                lease = policy.acquire(RouteRequest(scope=scope, provider="youtube"))
                self.assertEqual(lease.mode, "proxy")
                self.assertEqual(lease.proxy_url, endpoint)
            for provider in ("twitch", "niconico", None, ""):
                with self.subTest(scope=scope, provider=provider):
                    lease = policy.acquire(RouteRequest(scope=scope, provider=provider))
                    self.assertEqual(lease.mode, "inherit")
                    self.assertIsNone(lease.proxy_url)

        for scope in (
            "telegram.control.receive",
            "telegram.control.send",
            "telegram.delivery.bot_api",
            "telegram.delivery.mtproto",
        ):
            with self.subTest(scope=scope):
                self.assertEqual(policy.acquire(RouteRequest(scope)).mode, "direct")

    def test_unlisted_provider_does_not_advance_the_pool(self):
        config = load_proxy_config(
            {
                "routes": ["http://127.0.0.1:7890", "http://127.0.0.1:7891"],
                "scopes": {"media.download": "proxy"},
                "proxy_providers": [" YouTube ", "custom"],
            }
        )
        policy = RoutePoolPolicy(config)
        first = policy.acquire(RouteRequest("media.download", provider="youtube"))
        other = policy.acquire(RouteRequest("media.download", provider="youtube-extra"))
        second = policy.acquire(RouteRequest("media.download", provider=" CUSTOM "))

        self.assertEqual(other.mode, "inherit")
        self.assertEqual((first.mode, second.mode), ("proxy", "proxy"))
        self.assertNotEqual(first.route_id, second.route_id)

    def test_proxy_providers_preserve_direct_and_inherit(self):
        config = load_proxy_config(
            {
                "proxy_providers": ["youtube"],
                "scopes": {"media.probe": "inherit", "media.download": "direct"},
            }
        )
        policy = RoutePoolPolicy(config)

        for provider in ("youtube", "twitch", None):
            with self.subTest(provider=provider):
                probe = policy.acquire(RouteRequest("media.probe", provider=provider))
                download = policy.acquire(
                    RouteRequest("media.download", provider=provider)
                )
                self.assertEqual(probe.mode, "inherit")
                self.assertEqual(download.mode, "direct")

    def test_omitting_proxy_providers_keeps_scope_only_routing(self):
        config = load_proxy_config(
            {
                "routes": ["socks5h://127.0.0.1:7891"],
                "scopes": {"media.download": "proxy"},
            }
        )
        policy = RoutePoolPolicy(config)

        for provider in ("youtube", "twitch", "niconico", None):
            with self.subTest(provider=provider):
                request = RouteRequest("media.download", provider=provider)
                self.assertEqual(policy.acquire(request).mode, "proxy")

    def test_cooldown_only_affects_matching_providers(self):
        for fail_closed in (True, False):
            with self.subTest(fail_closed=fail_closed):
                config = load_proxy_config(
                    {
                        "routes": ["http://127.0.0.1:7890"],
                        "scopes": {"media.probe": "proxy"},
                        "proxy_providers": ["youtube"],
                        "fail_closed": fail_closed,
                    }
                )
                policy = RoutePoolPolicy(config)
                youtube = RouteRequest("media.probe", provider="youtube")
                policy.report(
                    youtube,
                    policy.acquire(youtube),
                    RouteOutcome(success=False, elapsed_seconds=0.1),
                )

                for provider in ("twitch", "niconico", None):
                    request = RouteRequest("media.probe", provider=provider)
                    self.assertEqual(policy.acquire(request).mode, "inherit")
                if fail_closed:
                    with self.assertRaises(RouteUnavailable):
                        policy.acquire(youtube)
                else:
                    self.assertEqual(policy.acquire(youtube).mode, "direct")

    def test_failed_route_rotates_to_the_next_candidate(self):
        config = load_proxy_config(
            {
                "routes": [
                    "socks5h://127.0.0.1:7891",
                    "socks5h://127.0.0.1:7892",
                ],
                "scopes": {"media.download": "proxy"},
            }
        )
        policy = RoutePoolPolicy(config)
        request = RouteRequest(scope="media.download")
        first = policy.acquire(request)
        policy.report(
            request,
            first,
            RouteOutcome(success=False, elapsed_seconds=1, error_type="OSError"),
        )
        second = policy.acquire(request)

        self.assertNotEqual(first.route_id, second.route_id)

    def test_fail_closed_never_silently_returns_direct(self):
        config = load_proxy_config(
            {
                "routes": ["socks5h://127.0.0.1:7891"],
                "scopes": {"media.download": "proxy"},
            }
        )
        policy = RoutePoolPolicy(config)
        request = RouteRequest(scope="media.download")
        lease = policy.acquire(request)
        policy.report(
            request,
            lease,
            RouteOutcome(success=False, elapsed_seconds=0.1, error_type="OSError"),
        )
        with self.assertRaises(RouteUnavailable):
            policy.acquire(request)

    def test_websocket_feature_skips_incompatible_http_proxy(self):
        config = load_proxy_config(
            {
                "routes": [
                    "http://127.0.0.1:7890",
                    "socks5h://127.0.0.1:7891",
                ],
                "scopes": {"media.probe": "proxy"},
            }
        )
        policy = RoutePoolPolicy(config)

        lease = policy.acquire(
            RouteRequest(
                scope="media.probe",
                provider="niconico",
                features=frozenset({"websocket"}),
            )
        )

        self.assertTrue((lease.proxy_url or "").startswith("socks5h://"))


class MihomoGatewayTest(unittest.TestCase):
    def test_generated_config_uses_provider_health_check_and_url_test(self):
        config = load_proxy_config(
            {
                "mihomo": {
                    "enabled": True,
                    "subscription_url": "https://example.test/private-subscription",
                    "listen_port": 17991,
                }
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            gateway = MihomoGateway(config.mihomo, Path(tmp))
            rendered = gateway._render_config()

        self.assertIn("proxy-providers:", rendered)
        self.assertIn("type: url-test", rendered)
        self.assertIn("MATCH,ASMR-AUTO", rendered)
        self.assertIn("17991", rendered)

    def test_startup_log_detail_redacts_subscription_url(self):
        subscription = "https://example.test/private?token=secret"
        config = load_proxy_config(
            {
                "mihomo": {
                    "enabled": True,
                    "subscription_url": subscription,
                }
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            gateway = MihomoGateway(config.mihomo, Path(tmp))
            gateway.log_path.write_text(
                f"could not load {subscription}\n",
                encoding="utf-8",
            )

            detail = gateway._redacted_log_tail()

        self.assertNotIn(subscription, detail)
        self.assertNotIn("token=secret", detail)
        self.assertIn("<redacted-subscription-url>", detail)


class ExtensionRegistrationTest(unittest.TestCase):
    def test_extension_registers_one_policy_and_http_transport(self):
        registrar = mock.Mock()
        context = mock.Mock(
            config={
                "routes": ["socks5h://127.0.0.1:7891"],
                "scopes": {"media.download": "proxy"},
            },
            data_dir=Path("/tmp/proxy-router-test"),
        )
        extension = ProxyRouterExtension()
        extension.register(registrar, context)

        registrar.set_connection_policy.assert_called_once()
        registrar.set_http_transport.assert_called_once()

    def test_fail_closed_start_rejects_an_unreachable_proxy_pool(self):
        registrar = mock.Mock()
        context = mock.Mock(
            config={
                "routes": ["socks5h://127.0.0.1:7891"],
                "scopes": {"media.download": "proxy"},
            },
            data_dir=Path("/tmp/proxy-router-test"),
        )
        extension = ProxyRouterExtension()
        extension.register(registrar, context)
        with (
            mock.patch.object(
                extension.policy,
                "check_local_endpoints",
                return_value={"proxy": False},
            ),
            self.assertRaisesRegex(RouteUnavailable, "unavailable"),
        ):
            extension.start()


if __name__ == "__main__":
    unittest.main()
