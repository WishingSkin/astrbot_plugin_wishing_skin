"""Platform identifier mapping between AstrBot adapters and wishingskin.bot-bridge."""

_QQ_ADAPTERS = frozenset({
    "aiocqhttp",
    "qq_official",
    "qq_official_webhook",
    "onebot",
    "onebot_v11",
    "napcat",
    "snowluma",
    "qq",
})

_DISCORD_ADAPTERS = frozenset({"discord"})
_KOOK_ADAPTERS = frozenset({"kook"})


def map_platform_name(raw_platform: str | None) -> str | None:
    """Map an AstrBot platform adapter name to WishingSkin's canonical platform key.

    Returns one of ``"qq"``, ``"discord"``, ``"kook"``, or ``None`` if unsupported.
    """
    name = str(raw_platform or "").strip().lower()
    if not name:
        return None
    if name in _QQ_ADAPTERS:
        return "qq"
    if name in _DISCORD_ADAPTERS:
        return "discord"
    if name in _KOOK_ADAPTERS:
        return "kook"
    return None
