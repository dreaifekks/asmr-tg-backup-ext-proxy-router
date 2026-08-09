from __future__ import annotations

from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener, urlopen

import urllib3
from urllib3.contrib.socks import SOCKSProxyManager

from ytb_tg_backup.extension_api import HttpRequest, HttpResponse, HttpTransport, RouteLease


class ProxyHttpTransport(HttpTransport):
    def request(self, request: HttpRequest, route: RouteLease) -> HttpResponse:
        if route.mode == "proxy":
            return self._proxy_request(request, route.proxy_url or "")
        return self._urllib_request(request, direct=route.mode == "direct")

    def _urllib_request(self, request: HttpRequest, *, direct: bool) -> HttpResponse:
        opener = build_opener(ProxyHandler({})).open if direct else urlopen
        raw_request = Request(
            request.url,
            data=request.body,
            headers=dict(request.headers),
            method=request.method.upper(),
        )
        try:
            response = opener(raw_request, timeout=request.timeout_seconds)
        except HTTPError as exc:
            response = exc
        with response:
            body = response.read(request.max_response_bytes + 1)
            _check_size(body, request.max_response_bytes)
            return HttpResponse(
                status=int(response.status),
                url=str(response.geturl()),
                headers={str(key): str(value) for key, value in response.headers.items()},
                body=body,
            )

    def _proxy_request(self, request: HttpRequest, proxy_url: str) -> HttpResponse:
        if request.max_response_bytes <= 0:
            raise ValueError("max_response_bytes must be positive")
        scheme = urlsplit(proxy_url).scheme.lower()
        if scheme.startswith("socks"):
            manager = SOCKSProxyManager(proxy_url, retries=False)
        elif scheme in {"http", "https"}:
            manager = urllib3.ProxyManager(proxy_url, retries=False)
        else:
            raise ValueError(f"unsupported proxy URL scheme: {scheme}")
        response = manager.request(
            request.method.upper(),
            request.url,
            body=request.body,
            headers=dict(request.headers),
            timeout=urllib3.Timeout(total=request.timeout_seconds),
            preload_content=False,
            redirect=True,
        )
        try:
            body = bytes(response.read(request.max_response_bytes + 1))
            _check_size(body, request.max_response_bytes)
            return HttpResponse(
                status=int(response.status),
                url=str(response.geturl()),
                headers={str(key): str(value) for key, value in response.headers.items()},
                body=body,
            )
        finally:
            response.release_conn()
            manager.clear()


def _check_size(body: bytes, maximum: int) -> None:
    if len(body) > maximum:
        raise ValueError(f"HTTP response exceeded {maximum} bytes")
