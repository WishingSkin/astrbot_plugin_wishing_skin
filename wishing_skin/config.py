"""Typed configuration loader and validation for AstrBotConfig."""

from dataclasses import dataclass
import re
from typing import Any, Mapping
from urllib.parse import urlparse

DEFAULT_PLUGIN_ID = "wishingskin.bot-bridge"
_PLUGIN_ID_RE = re.compile(r"^[a-z0-9]+(?:[._-][a-z0-9]+)*$")


@dataclass(frozen=True)
class PluginSettings:
    site_url: str
    bot_api_secret: str
    plugin_id: str = DEFAULT_PLUGIN_ID
    request_timeout: int = 15
    send_render_image: bool = True
    default_render_view: str = "full"
    allow_private_render_fetch: bool = False

    def validate(self) -> str | None:
        """Return a user-friendly Chinese error message if required settings are invalid."""
        if not self.site_url:
            return "插件尚未配置 site_url（WishingSkin 站点地址），请先在 AstrBot 管理面板填写。"
        parsed = urlparse(self.site_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return "site_url 必须是以 http:// 或 https:// 开头的有效站点地址。"
        if not self.bot_api_secret:
            return "插件尚未配置 bot_api_secret，请与 WishingSkin 后台「群聊机器人桥接」保持一致。"
        if not _PLUGIN_ID_RE.match(self.plugin_id):
            return "plugin_id 格式无效，仅支持小写字母、数字及 ._- 字符。"
        return None

    @property
    def command_endpoint(self) -> str:
        return f"{self.site_url}/api/plugins/{self.plugin_id}/bot/command"


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "1", "yes", "on"):
            return True
        if low in ("false", "0", "no", "off"):
            return False
    return default


def _as_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, num))


def parse_settings(raw: Mapping[str, Any] | None) -> PluginSettings:
    """Normalize raw AstrBotConfig mapping into validated PluginSettings."""
    data = raw if isinstance(raw, Mapping) else {}
    site_url = str(data.get("site_url", "") or "").strip().rstrip("/")
    bot_api_secret = str(data.get("bot_api_secret", "") or "").strip()
    plugin_id = str(data.get("plugin_id", DEFAULT_PLUGIN_ID) or DEFAULT_PLUGIN_ID).strip() or DEFAULT_PLUGIN_ID
    timeout = _as_int(data.get("request_timeout", 15), 15, 5, 60)
    send_render_image = _as_bool(data.get("send_render_image", True), True)
    raw_view = str(data.get("default_render_view", "full") or "full").strip().lower()
    default_render_view = "head" if raw_view == "head" else "full"
    allow_private_render_fetch = _as_bool(data.get("allow_private_render_fetch", False), False)
    return PluginSettings(
        site_url=site_url,
        bot_api_secret=bot_api_secret,
        plugin_id=plugin_id,
        request_timeout=timeout,
        send_render_image=send_render_image,
        default_render_view=default_render_view,
        allow_private_render_fetch=allow_private_render_fetch,
    )
