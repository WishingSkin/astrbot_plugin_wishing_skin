"""Command argument validation and help text helpers."""

from dataclasses import dataclass
import re

CHAR_NAME_RE = re.compile(r"^[A-Za-z0-9_]{3,16}$")
CODE_RE = re.compile(r"^[A-HJ-NP-Z2-9]{8}$", re.ASCII)

_HEAD_TOKENS = frozenset({"head", "avatar", "face", "头像"})
_FULL_TOKENS = frozenset({"full", "body", "全身", "立绘"})


@dataclass(frozen=True)
class ParsedRenderArgs:
    char_name: str
    view: str


def normalize_bind_code(raw: str | None) -> str | None:
    """Validate and uppercase a one-time binding code."""
    code = str(raw or "").strip().upper()
    if not CODE_RE.fullmatch(code):
        return None
    return code


def parse_render_args(char_name: str | None, view: str | None, default_view: str = "full") -> tuple[ParsedRenderArgs | None, str | None]:
    """Validate character name and optional view selector for /ws render."""
    name = str(char_name or "").strip()
    if not name:
        return None, "用法：/ws render <3-16位角色名> [full|head]"
    if not CHAR_NAME_RE.match(name):
        return None, "角色名格式无效：仅支持 3–16 位英文字母、数字与下划线。"

    fallback_view = "head" if str(default_view or "").strip().lower() == "head" else "full"
    raw_view = str(view or "").strip().lower()
    if not raw_view:
        resolved_view = fallback_view
    elif raw_view in _HEAD_TOKENS:
        resolved_view = "head"
    elif raw_view in _FULL_TOKENS:
        resolved_view = "full"
    else:
        return None, "视角参数无效，仅支持 full（全身）或 head（头像）。"
    return ParsedRenderArgs(char_name=name, view=resolved_view), None


def format_help_text() -> str:
    """Return concise multilingual-friendly command help for AstrBot chat replies."""
    return "\n".join([
        "WishingSkin 皮肤站指令（别名 /皮肤站）：",
        "• /ws bind <绑定码> — 关联站点账号（请在站点「工具箱 → 群聊机器人绑定」生成）",
        "• /ws checkin — 每日签到（与网页端共享防重锁）",
        "• /ws points — 查询当前积分与角色数",
        "• /ws profile — 查看账号摘要信息",
        "• /ws render <角色名> [full|head] — 查询角色立绘或头像渲染图",
        "• /ws unbind — 解除当前群聊账号绑定",
        "• /ws help — 查看本帮助",
    ])
