"""HTTP client for wishingskin.bot-bridge with aiohttp + stdlib fallback and SSRF guards."""

import asyncio
import ipaddress
import json
import logging
import re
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

MSG_NOT_CONFIGURED = "皮肤站桥接插件尚未完成配置，请联系机器人管理员。"
MSG_TIMEOUT = "皮肤站响应超时，请稍后再试。"
MSG_CONNECT_FAILED = "暂时无法连接到皮肤站服务，请稍后再试或联系管理员。"
MSG_BAD_CONFIG = "皮肤站接口配置异常，请联系管理员。"
MSG_BAD_RESPONSE = "皮肤站返回了异常响应，请稍后再试。"
MSG_UNAVAILABLE_OR_AUTH = "皮肤站服务暂不可用或鉴权异常，请联系管理员。"
MSG_ACTION_UNAVAILABLE = "当前操作暂不可用，请检查指令或稍后再试。"
MSG_RENDER_FETCH_FAILED = "暂时无法获取角色渲染图，请稍后再试。"

_UNSAFE_CHAT_RE = re.compile(
    r"(?i)("
    r"127\.0\.0\.1|localhost|0\.0\.0\.0|::1"
    r"|https?://|ssl:|connect\s+call\s+failed|connection\s+(?:refused|reset|error)|errno"
    r"|traceback|host\s+api|allow_private_render_fetch|content-type"
    r"|bot_api_secret|site_url|plugin_id|sk-[a-z0-9_-]{6,}"
    r"|\b\d{1,3}(?:\.\d{1,3}){3}:\d{2,5}\b"
    r")"
)


class BridgeError(RuntimeError):
    """Error separating safe chat user_message from server-only detail."""

    def __init__(self, user_message: str, *, detail: str = "", status: int = 0) -> None:
        super().__init__(detail or user_message)
        self.user_message = user_message
        self.detail = detail or user_message
        self.status = status


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise HTTPError(req.full_url, code, f"blocked redirect HTTP {code}", headers, fp)


def redact_secret(text: str, *secrets: str) -> str:
    """Mask any configured secret values before returning or logging messages."""
    out = str(text or "")
    for secret in secrets:
        s = str(secret or "").strip()
        if s:
            out = out.replace(s, "***")
    return out


def _is_safe_chat_text(text: str) -> bool:
    s = str(text or "").strip()
    if not s or len(s) > 280:
        return False
    return _UNSAFE_CHAT_RE.search(s) is None


def sanitize_user_reply(raw: Any, *secrets: str, fallback: str = MSG_ACTION_UNAVAILABLE) -> str:
    """Return raw text only if it contains no secrets or internal host/debug details."""
    if raw is None:
        return fallback
    cleaned = redact_secret(str(raw), *secrets).strip()
    if "***" in cleaned or not _is_safe_chat_text(cleaned):
        return fallback
    return cleaned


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


_CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")
_CLOUD_METADATA_IPS = frozenset({ipaddress.ip_address("100.100.100.200")})


def _is_always_blocked_ip(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return addr.is_link_local or addr.is_multicast or addr.is_unspecified or addr in _CLOUD_METADATA_IPS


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
        or (isinstance(addr, ipaddress.IPv4Address) and addr in _CGNAT_NETWORK)
        or not addr.is_global
    )


def is_public_display_url(raw_url: str | None) -> bool:
    """Return True only for URLs safe to display publicly in chat messages."""
    candidate = str(raw_url or "").strip()
    if not candidate:
        return False
    parsed = urlparse(candidate)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    host = parsed.hostname.strip().lower().rstrip(".")
    if not host or host == "localhost" or host.endswith(".local") or host.endswith(".internal"):
        return False
    try:
        ip_addr = ipaddress.ip_address(host)
    except ValueError:
        # Reject single-label internal service names like Docker hostname "wishingskin".
        return "." in host
    return not _is_non_public_ip(ip_addr)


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


def _validate_render_target(target_url: str, site_url: str, allow_private: bool) -> None:
    parsed = urlparse(target_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise BridgeError(MSG_RENDER_FETCH_FAILED, detail="invalid render target URL")
    host = parsed.hostname
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if _same_origin(target_url, site_url):
        # Still guard against link-local metadata even if someone misconfigures site_url.
        _check_resolved_ips(host, port, allow_private=True)
        return
    _check_resolved_ips(host, port, allow_private=allow_private)


def _check_resolved_ips(host: str, port: int, *, allow_private: bool) -> None:
    ips: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    try:
        ips.append(ipaddress.ip_address(host))
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise BridgeError(MSG_RENDER_FETCH_FAILED, detail=f"DNS resolution failed: {exc}") from exc
        for info in infos:
            sockaddr = info[4]
            if sockaddr:
                try:
                    ips.append(ipaddress.ip_address(sockaddr[0]))
                except ValueError:
                    continue
    if not ips:
        raise BridgeError(MSG_RENDER_FETCH_FAILED, detail="no IP resolved for render host")
    for ip_addr in ips:
        if _is_always_blocked_ip(ip_addr):
            raise BridgeError(MSG_RENDER_FETCH_FAILED, detail=f"blocked unsafe render IP: {ip_addr}")
        if not allow_private and _is_non_public_ip(ip_addr):
            raise BridgeError(
                MSG_RENDER_FETCH_FAILED,
                detail=f"blocked non-public render IP {ip_addr} (allow_private_render_fetch=false)",
            )


async def _read_aiohttp_limited(
    content: Any,
    limit: int,
    *,
    error_message: str,
    detail_label: str,
    status: int = 0,
) -> bytes:
    """Read an aiohttp StreamReader chunk by chunk, rejecting payloads over limit."""
    buf = bytearray()
    async for chunk in content.iter_chunked(65536):
        buf.extend(chunk)
        if len(buf) > limit:
            raise BridgeError(error_message, detail=detail_label, status=status)
    return bytes(buf)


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
            raise BridgeError(MSG_NOT_CONFIGURED, detail=err_msg)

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
            raise BridgeError(MSG_TIMEOUT, detail="request timed out") from exc
        except Exception as exc:
            raise BridgeError(
                MSG_CONNECT_FAILED,
                detail=redact_secret(f"{type(exc).__name__}: {exc}", secret),
            ) from exc

        try:
            data = json.loads(raw.decode("utf-8", errors="replace")) if raw else {}
        except json.JSONDecodeError:
            data = {}
        if not isinstance(data, dict):
            data = {}

        if status >= 400:
            raw_err = redact_secret(str(data.get("reply") or data.get("error") or ""), secret)
            detail = redact_secret(f"HTTP {status}: {raw_err or 'empty error body'}", secret)
            if status in (400, 403, 404, 409):
                safe_msg = sanitize_user_reply(
                    data.get("reply"),
                    secret,
                    fallback=sanitize_user_reply(data.get("error"), secret, fallback=MSG_ACTION_UNAVAILABLE),
                )
                raise BridgeError(safe_msg, detail=detail, status=status)
            raise BridgeError(MSG_UNAVAILABLE_OR_AUTH, detail=detail, status=status)
        if not data:
            raise BridgeError(MSG_BAD_RESPONSE, detail=f"HTTP {status}: empty or invalid JSON body", status=status)
        return data

    async def fetch_render_image(self, raw_url: str | None) -> bytes:
        """Download a character render PNG with SSRF, content-type, and 8 MiB caps."""
        target_url = resolve_render_url(self._settings.site_url, raw_url)
        if not target_url:
            raise BridgeError(MSG_RENDER_FETCH_FAILED, detail="empty render URL")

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
            raise BridgeError(MSG_RENDER_FETCH_FAILED, detail="render fetch timed out") from exc
        except Exception as exc:
            raise BridgeError(
                MSG_RENDER_FETCH_FAILED,
                detail=redact_secret(f"{type(exc).__name__}: {exc}", secret),
            ) from exc

        if status != 200:
            raise BridgeError(MSG_RENDER_FETCH_FAILED, detail=f"render HTTP {status}", status=status)
        if not content_type.lower().startswith("image/"):
            raise BridgeError(MSG_RENDER_FETCH_FAILED, detail=f"non-image Content-Type: {content_type or 'unknown'}")
        if not body:
            raise BridgeError(MSG_RENDER_FETCH_FAILED, detail="empty render image body")
        return body

    async def _aiohttp_post_json(self, session: Any, url: str, payload: dict[str, Any]) -> tuple[int, bytes]:
        timeout = aiohttp.ClientTimeout(total=self._settings.request_timeout)
        async with session.post(
            url,
            json=payload,
            headers={"Accept": "application/json"},
            allow_redirects=False,
            timeout=timeout,
        ) as resp:
            if 300 <= resp.status < 400:
                raise BridgeError(MSG_BAD_CONFIG, detail=f"blocked redirect HTTP {resp.status}", status=resp.status)
            body = await _read_aiohttp_limited(
                resp.content,
                MAX_COMMAND_RESPONSE_BYTES,
                error_message=MSG_BAD_RESPONSE,
                detail_label="command response exceeded size limit",
                status=resp.status,
            )
            return resp.status, body

    async def _aiohttp_get_bytes(self, session: Any, url: str, limit: int) -> tuple[int, str, bytes]:
        timeout = aiohttp.ClientTimeout(total=self._settings.request_timeout)
        async with session.get(url, allow_redirects=False, timeout=timeout) as resp:
            if 300 <= resp.status < 400:
                raise BridgeError(MSG_RENDER_FETCH_FAILED, detail=f"blocked render redirect HTTP {resp.status}", status=resp.status)
            ctype = resp.headers.get("Content-Type", "")
            body = await _read_aiohttp_limited(
                resp.content,
                limit,
                error_message=MSG_RENDER_FETCH_FAILED,
                detail_label="render image exceeded 8 MiB limit",
                status=resp.status,
            )
            return resp.status, ctype, body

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
                    raise BridgeError(MSG_BAD_RESPONSE, detail="command response exceeded size limit", status=resp.status)
                return resp.status, raw
        except HTTPError as exc:
            try:
                if 300 <= exc.code < 400:
                    raise BridgeError(MSG_BAD_CONFIG, detail=f"blocked redirect HTTP {exc.code}", status=exc.code) from exc
                raw = exc.read(MAX_COMMAND_RESPONSE_BYTES) if exc.fp else b""
                return exc.code, raw
            finally:
                exc.close()
        except URLError as exc:
            raise BridgeError(
                MSG_CONNECT_FAILED,
                detail=redact_secret(f"URLError: {exc.reason}", self._settings.bot_api_secret),
            ) from exc

    def _urllib_get_bytes(self, url: str, limit: int) -> tuple[int, str, bytes]:
        req = Request(url, headers={"Accept": "image/*"}, method="GET")
        try:
            with self._opener.open(req, timeout=self._settings.request_timeout) as resp:
                ctype = resp.headers.get("Content-Type", "")
                raw = resp.read(limit + 1)
                if len(raw) > limit:
                    raise BridgeError(MSG_RENDER_FETCH_FAILED, detail="render image exceeded 8 MiB limit")
                return resp.status, ctype, raw
        except HTTPError as exc:
            try:
                if 300 <= exc.code < 400:
                    raise BridgeError(MSG_RENDER_FETCH_FAILED, detail=f"blocked render redirect HTTP {exc.code}", status=exc.code) from exc
                _LOGGER.debug("render image HTTP error %s", exc.code)
                return exc.code, "", b""
            finally:
                exc.close()
        except URLError as exc:
            raise BridgeError(
                MSG_RENDER_FETCH_FAILED,
                detail=redact_secret(f"URLError: {exc.reason}", self._settings.bot_api_secret),
            ) from exc
