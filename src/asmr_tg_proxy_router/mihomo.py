from __future__ import annotations

import json
from pathlib import Path
import shutil
import socket
import subprocess
import time

from .config import MihomoConfig


class MihomoGateway:
    def __init__(self, config: MihomoConfig, state_dir: Path):
        self.config = config
        self.state_dir = state_dir
        self.process: subprocess.Popen[str] | None = None
        self.config_path = state_dir / "mihomo.generated.yaml"
        self.log_path = state_dir / "mihomo.log"
        self._log_handle = None

    def start(self) -> None:
        if not self.config.enabled:
            return
        binary = shutil.which(self.config.binary)
        if binary is None:
            raise RuntimeError(
                f"Mihomo executable not found: {self.config.binary}; "
                "install Mihomo or configure static.socks5_port"
            )
        self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.state_dir.chmod(0o700)
        self.config_path.write_text(self._render_config(), encoding="utf-8")
        self.config_path.chmod(0o600)
        self._log_handle = self.log_path.open("a", encoding="utf-8")
        self.log_path.chmod(0o600)
        try:
            self.process = subprocess.Popen(
                [binary, "-d", str(self.state_dir), "-f", str(self.config_path)],
                text=True,
                stdout=self._log_handle,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        except Exception:
            self._close_log()
            raise
        deadline = time.monotonic() + self.config.startup_timeout_seconds
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                detail = self._redacted_log_tail()
                self._close_log()
                raise RuntimeError(
                    f"Mihomo exited during startup: {detail[-500:]}"
                )
            try:
                with socket.create_connection(
                    (self.config.listen_host, self.config.listen_port),
                    timeout=0.5,
                ):
                    return
            except OSError:
                time.sleep(0.2)
        self.stop()
        raise RuntimeError("Mihomo did not open its local proxy port before timeout")

    def stop(self) -> None:
        process = self.process
        self.process = None
        if process is None:
            self._close_log()
            return
        if process.poll() is not None:
            self._close_log()
            return
        process.terminate()
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)
        finally:
            self._close_log()

    def _log_tail(self) -> str:
        if self._log_handle is not None:
            self._log_handle.flush()
        try:
            return self.log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
        except OSError:
            return ""

    def _redacted_log_tail(self) -> str:
        detail = self._log_tail()
        subscription_url = self.config.subscription_url
        if subscription_url:
            detail = detail.replace(subscription_url, "<redacted-subscription-url>")
        return detail

    def _close_log(self) -> None:
        handle = self._log_handle
        self._log_handle = None
        if handle is not None:
            handle.close()

    def _render_config(self) -> str:
        quote = lambda value: json.dumps(value, ensure_ascii=False)
        return "\n".join(
            [
                f"mixed-port: {self.config.listen_port}",
                f"bind-address: {quote(self.config.listen_host)}",
                "allow-lan: false",
                "mode: rule",
                "log-level: warning",
                "ipv6: true",
                "proxy-providers:",
                "  subscription:",
                "    type: http",
                f"    url: {quote(self.config.subscription_url)}",
                "    path: ./providers/subscription.yaml",
                f"    interval: {self.config.refresh_seconds}",
                "    health-check:",
                "      enable: true",
                f"      url: {quote(self.config.health_check_url)}",
                f"      interval: {self.config.health_check_seconds}",
                "proxy-groups:",
                "  - name: ASMR-AUTO",
                "    type: url-test",
                "    use:",
                "      - subscription",
                f"    url: {quote(self.config.health_check_url)}",
                f"    interval: {self.config.health_check_seconds}",
                "    lazy: false",
                "    timeout: 5000",
                "    expected-status: 200-299",
                "rules:",
                "  - MATCH,ASMR-AUTO",
                "",
            ]
        )
