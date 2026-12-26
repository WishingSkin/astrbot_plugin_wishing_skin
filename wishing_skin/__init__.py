"""WishingSkin AstrBot v4 bridge plugin core package."""

from .client import BridgeClient, BridgeError, redact_secret, resolve_render_url
from .commands import ParsedRenderArgs, format_help_text, parse_render_args
from .config import PluginSettings, parse_settings
from .platform import map_platform_name

__all__ = [
    "BridgeClient",
    "BridgeError",
    "ParsedRenderArgs",
    "PluginSettings",
    "format_help_text",
    "map_platform_name",
    "parse_render_args",
    "parse_settings",
    "redact_secret",
    "resolve_render_url",
]
