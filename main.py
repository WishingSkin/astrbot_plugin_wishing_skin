"""WishingSkin official AstrBot v4 bridge plugin (no deprecated @register)."""

from pathlib import Path
import sys

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
import astrbot.api.message_components as Comp
from astrbot.api.star import Context, Star

if __package__:
    from .wishing_skin.client import BridgeClient, BridgeError, is_public_display_url, redact_secret, resolve_render_url
    from .wishing_skin.commands import format_help_text, normalize_bind_code, parse_render_args
    from .wishing_skin.config import parse_settings
    from .wishing_skin.platform import map_platform_name
else:
    _PLUGIN_DIR = str(Path(__file__).resolve().parent)
    if _PLUGIN_DIR not in sys.path:
        sys.path.insert(0, _PLUGIN_DIR)
    from wishing_skin.client import BridgeClient, BridgeError, is_public_display_url, redact_secret, resolve_render_url
    from wishing_skin.commands import format_help_text, normalize_bind_code, parse_render_args
    from wishing_skin.config import parse_settings
    from wishing_skin.platform import map_platform_name


class WishingSkinPlugin(Star):
    """AstrBot v4 plugin connecting chat platforms to wishingskin.bot-bridge."""

    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        self._settings = parse_settings(self.config)
        self._client = BridgeClient(self._settings)

    async def initialize(self) -> None:
        self._refresh_settings()
        err = self._settings.validate()
        if err:
            logger.warning("[WishingSkin] 插件配置尚不完整：%s", err)
        else:
            logger.info(
                "[WishingSkin] 插件已就绪，目标插件：%s",
                self._settings.plugin_id,
            )

    async def terminate(self) -> None:
        await self._client.close()

    def _refresh_settings(self):
        self._settings = parse_settings(self.config)
        self._client.update_settings(self._settings)
        return self._settings

    def _resolve_platform(self, event: AstrMessageEvent) -> str | None:
        getter = getattr(event, "get_platform_name", None)
        raw = getter() if callable(getter) else ""
        return map_platform_name(raw)

    async def _invoke_bridge(
        self,
        event: AstrMessageEvent,
        command: str,
        args: list[str] | None = None,
    ) -> dict | str:
        settings = self._refresh_settings()
        cfg_err = settings.validate()
        if cfg_err:
            logger.warning("[WishingSkin] 插件配置尚不完整：%s", cfg_err)
            return "皮肤站桥接插件尚未完成配置，请联系机器人管理员。"

        platform = self._resolve_platform(event)
        if not platform:
            return "当前聊天平台暂不受 wishingskin.bot-bridge 支持（仅支持 QQ / Discord / KOOK）。"

        sender_id = str(event.get_sender_id() or "").strip()
        if not sender_id:
            return "无法识别当前发送者账号 ID。"
        sender_name = str(event.get_sender_name() or "").strip()

        try:
            return await self._client.send_command(
                platform=platform,
                external_id=sender_id,
                external_name=sender_name,
                command=command,
                args=args,
            )
        except BridgeError as exc:
            safe_detail = redact_secret(exc.detail, settings.bot_api_secret)
            logger.warning("[WishingSkin] 命令 %s 调用失败：%s", command, safe_detail)
            return exc.user_message
        except Exception as exc:
            safe_detail = redact_secret(f"{type(exc).__name__}: {exc}", settings.bot_api_secret)
            logger.warning("[WishingSkin] 命令 %s 发生未预期异常：%s", command, safe_detail)
            return "请求处理失败，请稍后再试。"

    @filter.command_group("ws", alias={"皮肤站"})
    def ws(self):
        """WishingSkin 皮肤站绑定、签到、积分与立绘查询指令组。"""
        pass

    @ws.command("help", alias={"帮助"})
    async def cmd_help(self, event: AstrMessageEvent):
        """查看 WishingSkin 皮肤站指令说明。"""
        event.stop_event()
        yield event.plain_result(format_help_text())

    @ws.command("bind", alias={"绑定"})
    async def cmd_bind(self, event: AstrMessageEvent, code: str = ""):
        """使用站点一次性绑定码关联账号，例如：/ws bind ABCD2345。"""
        event.stop_event()
        normalized = normalize_bind_code(code)
        if not normalized:
            yield event.plain_result("用法：/ws bind <8位绑定码>\n请先在站点「工具箱 → 群聊机器人绑定」生成绑定码。")
            return
        res = await self._invoke_bridge(event, "bind", [normalized])
        if isinstance(res, str):
            yield event.plain_result(res)
            return
        yield event.plain_result(str(res.get("reply") or "绑定操作已完成。"))

    @ws.command("unbind", alias={"解绑"})
    async def cmd_unbind(self, event: AstrMessageEvent):
        """解除当前群聊账号与 WishingSkin 站点的绑定。"""
        event.stop_event()
        res = await self._invoke_bridge(event, "unbind")
        if isinstance(res, str):
            yield event.plain_result(res)
            return
        yield event.plain_result(str(res.get("reply") or "已解除当前群聊账号绑定。"))

    @ws.command("checkin", alias={"签到"})
    async def cmd_checkin(self, event: AstrMessageEvent):
        """执行 WishingSkin 每日签到（与网页端共享防重锁）。"""
        event.stop_event()
        res = await self._invoke_bridge(event, "checkin")
        if isinstance(res, str):
            yield event.plain_result(res)
            return
        yield event.plain_result(str(res.get("reply") or "签到请求已处理。"))

    @ws.command("points", alias={"积分"})
    async def cmd_points(self, event: AstrMessageEvent):
        """查询已绑定账号的当前积分与角色数。"""
        event.stop_event()
        res = await self._invoke_bridge(event, "points")
        if isinstance(res, str):
            yield event.plain_result(res)
            return
        yield event.plain_result(str(res.get("reply") or "积分查询完成。"))

    @ws.command("profile", alias={"资料", "me"})
    async def cmd_profile(self, event: AstrMessageEvent):
        """查询已绑定账号的基本资料摘要。"""
        event.stop_event()
        res = await self._invoke_bridge(event, "profile")
        if isinstance(res, str):
            yield event.plain_result(res)
            return
        yield event.plain_result(str(res.get("reply") or "资料查询完成。"))

    @ws.command("render", alias={"立绘", "渲染"})
    async def cmd_render(self, event: AstrMessageEvent, char_name: str = "", view: str = ""):
        """查询角色 3D 全身立绘或头像，例如：/ws render Steve [full|head]。"""
        event.stop_event()
        settings = self._refresh_settings()
        parsed, err_msg = parse_render_args(char_name, view, default_view=settings.default_render_view)
        if err_msg or parsed is None:
            yield event.plain_result(err_msg or "用法：/ws render <3-16位角色名> [full|head]")
            return

        res = await self._invoke_bridge(event, "render", [parsed.char_name])
        if isinstance(res, str):
            yield event.plain_result(res)
            return

        ch = res.get("character") if isinstance(res.get("character"), dict) else {}
        model_label = "纤细手臂" if str(ch.get("model") or "").strip().lower() == "slim" else "经典手臂"
        caption = f"角色 {parsed.char_name}（{model_label}）"

        urls = res.get("urls") if isinstance(res.get("urls"), dict) else {}
        url_key = "headRender" if parsed.view == "head" else "fullRender"
        render_url = resolve_render_url(settings.site_url, urls.get(url_key))

        if settings.send_render_image and render_url:
            try:
                img_bytes = await self._client.fetch_render_image(render_url)
                yield event.chain_result([Comp.Plain(caption), Comp.Image.fromBytes(img_bytes)])
                return
            except BridgeError as exc:
                safe_detail = redact_secret(exc.detail, settings.bot_api_secret)
                logger.warning("[WishingSkin] 拉取渲染图失败：%s", safe_detail)
                if is_public_display_url(render_url):
                    yield event.plain_result(f"{caption}\n暂未能直接发送渲染图，可点击查看：{render_url}")
                else:
                    yield event.plain_result(f"{caption}\n暂未能生成角色渲染图，请稍后再试或联系管理员。")
                return
            except Exception as exc:
                safe_detail = redact_secret(f"{type(exc).__name__}: {exc}", settings.bot_api_secret)
                logger.warning("[WishingSkin] 拉取渲染图发生未预期异常：%s", safe_detail)
                yield event.plain_result(f"{caption}\n暂未能生成角色渲染图，请稍后再试或联系管理员。")
                return

        if is_public_display_url(render_url):
            yield event.plain_result(f"{caption}\n渲染图链接：{render_url}")
        else:
            yield event.plain_result(f"{caption}\n当前未启用渲染图直发，请联系管理员。")
