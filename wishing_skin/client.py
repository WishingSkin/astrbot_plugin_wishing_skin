"""HTTP client for wishingskin.bot-bridge with aiohttp + stdlib fallback and SSRF guards."""

import asyncio
import ipaddress
import json
import logging
import socket
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .config import PluginSettings

try:
    import aiohttp  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - AstrBot ships aiohttp; fallback aids bare unittest runs
    aiohttp = None

MAX_COMMAND_RESPONSE_BYTES = 1 * 1024 * 1024
MAX_RENDER_IMAGE_BYTES = 8 * 1024 * 1024

_LOGGER = logging.getLogger(__name__)


class BridgeError(RuntimeError):
    """Sanitized error returned to chat users or logs."""

    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise HTTPError(req.full_url, code, f"重定向已拦截（HTTP {code}）", headers, fp)


def redact_secret(text: str, *secrets: str) -> str:
    """Mask any configured secret values before returning or logging messages."""
    out = str(text or "")
    for secret in secrets:
        s = str(secret or "").strip()
        if s:
            out = out.replace(s, "***")
    return out


def resolve_render_url(site_url: str, raw_url: str | None) -> str:
    """Resolve relative render URLs returned by bot-bridge against site_url."""
    candidate = str(raw_url or "").strip()
    if not candidate:
        return ""
    parsed = urlparse(candidate)
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return candidate
    if candidate.startswith("/"):
        return urljoin(site_url.rstrip("/") + "/", candidate.lstrip("/"))
    return ""


def _same_origin(url_a: str, url_b: str) -> bool:
    pa = urlparse(url_a)
    pb = urlparse(url_b)
    if pa.scheme.lower() != pb.scheme.lower():
        return False
    if (pa.hostname or "").lower() != (pb.hostname or "").lower():
        return False
    port_a = pa.port or (443 if pa.scheme.lower() == "https" else 80)
    port_b = pb.port or (443 if pb.scheme.lower() == "https" else 80)
    return port_a == port_b


def _is_always_blocked_ip(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return addr.is_link_local or addr.is_multicast or addr.is_unspecified


def _is_non_public_ip(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_unspecified
        or addr.is_reserved
    )


def _validate_render_target(target_url: str, site_url: str, allow_private: bool) -> None:
    parsed = urlparse(target_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise BridgeError("渲染图地址无效")
    host = parsed.hostname
    if _same_origin(target_url, site_url):
        # Still guard against link-local metadata even if someone misconfigures site_url.
        _check_resolved_ips(host, parsed.port or (443 if parsed.scheme == "https" else 80), allow_private=True)
        return
    _check_resolved_ips(host, parsed.port or (443 if parsed.scheme == "https" else 80), allow_private=allow_private)


def _check_resolved_ips(host: str, port: int, *, allow_private: bool) -> None:
    ips: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    try:
        ips.append(ipaddress.ip_address(host))
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise BridgeError(f"无法解析渲染图主机地址：{exc}") from exc
        for info in infos:
            sockaddr = info[4]
            if sockaddr:
                try:
                    ips.append(ipaddress.ip_address(sockaddr[0]))
                except ValueError:
                    continue
    if not ips:
        raise BridgeError("未解析到可用的渲染图主机 IP")
    for ip_addr in ips:
        if _is_always_blocked_ip(ip_addr):
            raise BridgeError("已拦截不安全的渲染图目标地址（链路本地/组播/未指定 IP）")
        if not allow_private and _is_non_public_ip(ip_addr):
            raise BridgeError("渲染图地址指向内网/回环 IP；如确需访问，请在配置中开启 allow_private_render_fetch")


class BridgeClient:
    """Async HTTP client wrapping wishingskin.bot-bridge with secret redaction."""

    def __init__(self, settings: PluginSettings) -> None:
        self._settings = settings
        self._session: Any = None
        self._opener = build_opener(_NoRedirectHandler())

    def update_settings(self, settings: PluginSettings) -> None:
        self._settings = settings

    async def close(self) -> None:
        if self._session is not None:
            try:
                if not self._session.closed:
                    await self._session.close()
            finally:
                self._session = None

    def _ensure_aiohttp_session(self) -> Any:
        if aiohttp is None:
            return None
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(total=self._settings.request_timeout)
            self._session = aiohttp.ClientSession(timeout=timeout)
        return self._session

    async def send_command(
        self,
        *,
        platform: str,
        external_id: str,
        external_name: str,
        command: str,
        args: list[str] | None = None,
    ) -> dict[str, Any]:
        err_msg = self._settings.validate()
        if err_msg:
            raise BridgeError(err_msg)

        payload: dict[str, Any] = {
            "secret": self._settings.bot_api_secret,
            "platform": platform,
            "externalId": str(external_id),
            "externalName": str(external_name or "")[:64],
            "command": command,
            "args": list(args or []),
        }
        url = self._settings.command_endpoint
        secret = self._settings.bot_api_secret

        try:
            session = self._ensure_aiohttp_session()
            if session is not None:
                status, raw = await self._aiohttp_post_json(session, url, payload)
            else:
                status, raw = await asyncio.to_thread(self._urllib_post_json, url, payload)
        except BridgeError:
            raise
        except asyncio.TimeoutError as exc:
            raise BridgeError("请求 WishingSkin 站点超时，请稍后重试。") from exc
        except Exception as exc:
            raise BridgeError(
                redact_secret(f"无法连接 WishingSkin 站点：{exc}", secret)
            ) from exc

        try:
            data = json.loads(raw.decode("utf-8", errors="replace")) if raw else {}
        except json.JSONDecodeError:
            data = {}
        if not isinstance(data, dict):
            data = {}

        if status >= 400:
            reply_or_err = data.get("reply") or data.get("error") or f"站点返回 HTTP {status}"
            raise BridgeError(redact_secret(str(reply_or_err), secret), status=status)
        if not data:
            raise BridgeError(f"站点返回了无效响应（HTTP {status}）", status=status)
        return data

    async def fetch_render_image(self, raw_url: str | None) -> bytes:
        """Download a character render PNG with SSRF, content-type, and 8 MiB caps."""
        target_url = resolve_render_url(self._settings.site_url, raw_url)
        if not target_url:
            raise BridgeError("渲染图链接为空")

        await asyncio.to_thread(
            _validate_render_target,
            target_url,
            self._settings.site_url,
            self._settings.allow_private_render_fetch,
        )

        secret = self._settings.bot_api_secret
        try:
            session = self._ensure_aiohttp_session()
            if session is not None:
                status, content_type, body = await self._aiohttp_get_bytes(session, target_url, MAX_RENDER_IMAGE_BYTES)
            else:
                status, content_type, body = await asyncio.to_thread(
                    self._urllib_get_bytes, target_url, MAX_RENDER_IMAGE_BYTES
                )
        except BridgeError:
            raise
        except asyncio.TimeoutError as exc:
            raise BridgeError("拉取渲染图超时") from exc
        except Exception as exc:
            raise BridgeError(redact_secret(f"拉取渲染图失败：{exc}", secret)) from exc

        if status != 200:
            raise BridgeError(f"渲染图接口返回 HTTP {status}", status=status)
        if not content_type.lower().startswith("image/"):
            raise BridgeError(f"渲染图返回了非图片类型：{content_type or 'unknown'}")
        if not body:
            raise BridgeError("渲染图内容为空")
        return body

    async def _aiohttp_post_json(self, session: Any, url: str, payload: dict[str, Any]) -> tuple[int, bytes]:
        async with session.post(
            url,
            json=payload,
            headers={"Accept": "application/json"},
            allow_redirects=False,
        ) as resp:
            if 300 <= resp.status < 400:
                raise BridgeError(f"已拦截重定向响应（HTTP {resp.status}），请检查 site_url 是否正确", status=resp.status)
            body = await resp.content.read(MAX_COMMAND_RESPONSE_BYTES + 1)
            if len(body) > MAX_COMMAND_RESPONSE_BYTES:
                raise BridgeError("站点响应体过大", status=resp.status)
            return resp.status, body

    async def _aiohttp_get_bytes(self, session: Any, url: str, limit: int) -> tuple[int, str, bytes]:
        async with session.get(url, allow_redirects=False) as resp:
            if 300 <= resp.status < 400:
                raise BridgeError(f"已拦截渲染图重定向响应（HTTP {resp.status}）", status=resp.status)
            ctype = resp.headers.get("Content-Type", "")
            buf = bytearray()
            async for chunk in resp.content.iter_chunked(65536):
                buf.extend(chunk)
                if len(buf) > limit:
                    raise BridgeError("渲染图体积超出 8 MiB 上限")
            return resp.status, ctype, bytes(buf)

    def _urllib_post_json(self, url: str, payload: dict[str, Any]) -> tuple[int, bytes]:
        req = Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with self._opener.open(req, timeout=self._settings.request_timeout) as resp:
                raw = resp.read(MAX_COMMAND_RESPONSE_BYTES + 1)
                if len(raw) > MAX_COMMAND_RESPONSE_BYTES:
                    raise BridgeError("站点响应体过大", status=resp.status)
                return resp.status, raw
        except HTTPError as exc:
            try:
                if 300 <= exc.code < 400:
                    raise BridgeError(f"已拦截重定向响应（HTTP {exc.code}），请检查 site_url 是否正确", status=exc.code) from exc
                raw = exc.read(MAX_COMMAND_RESPONSE_BYTES) if exc.fp else b""
                return exc.code, raw
            finally:
                exc.close()
        except URLError as exc:
            raise BridgeError(redact_secret(f"网络请求失败：{exc.reason}", self._settings.bot_api_secret)) from exc

    def _urllib_get_bytes(self, url: str, limit: int) -> tuple[int, str, bytes]:
        req = Request(url, headers={"Accept": "image/*"}, method="GET")
        try:
            with self._opener.open(req, timeout=self._settings.request_timeout) as resp:
                ctype = resp.headers.get("Content-Type", "")
                raw = resp.read(limit + 1)
                if len(raw) > limit:
                    raise BridgeError("渲染图体积超出 8 MiB 上限")
                return resp.status, ctype, raw
        except HTTPError as exc:
            try:
                if 300 <= exc.code < 400:
                    raise BridgeError(f"已拦截渲染图重定向响应（HTTP {exc.code}）", status=exc.code) from exc
                _LOGGER.debug("render image HTTP error %s", exc.code)
                return exc.code, "", b""
            finally:
                exc.close()
        except URLError as exc:
            raise BridgeError(redact_secret(f"渲染图下载失败：{exc.reason}", self._settings.bot_api_secret)) from exc
