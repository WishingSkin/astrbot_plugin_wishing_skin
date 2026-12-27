"""Unit and local integration tests for astrbot_plugin_wishing_skin."""

import ast
import importlib.util
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
import tempfile
import threading
import types
import unittest
import zipfile

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.package import build_zip  # noqa: E402
from wishing_skin.client import (  # noqa: E402
    BridgeClient,
    BridgeError,
    MAX_RENDER_IMAGE_BYTES,
    is_public_display_url,
    redact_secret,
    resolve_render_url,
)
from wishing_skin.commands import CODE_RE, format_help_text, normalize_bind_code, parse_render_args  # noqa: E402
from wishing_skin.config import parse_settings  # noqa: E402
from wishing_skin.platform import map_platform_name  # noqa: E402

TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\rIDATx\x9cc`\x00\x01\x00"
    b"\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


class _BridgeHandler(BaseHTTPRequestHandler):
    secret = "top-secret-xyz-123"
    seen_payloads: list[dict] = []

    def log_message(self, format, *args):  # noqa: A002
        return

    def do_POST(self):  # noqa: N802
        if self.path == "/api/plugins/wishingskin.bot-bridge/bot/command":
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            body = json.loads(raw.decode("utf-8"))
            self.seen_payloads.append(body)
            if body.get("secret") != self.secret:
                resp = json.dumps({"ok": False, "error": f"bad secret {body.get('secret')}"}).encode("utf-8")
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return
            cmd = body.get("command")
            if cmd == "fail500":
                resp = json.dumps({"ok": False, "error": "panic: internal db 127.0.0.1:5432"}).encode("utf-8")
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
                return
            if cmd == "render":
                data = {
                    "ok": True,
                    "character": {"name": "Steve", "model": "slim"},
                    "reply": "角色 Steve 渲染图",
                    "urls": {
                        "fullRender": "/render/ok.png",
                        "headRender": "/render/head.png",
                    },
                }
            elif cmd == "render404":
                data = {
                    "ok": True,
                    "character": {"name": "Ghost", "model": "default"},
                    "reply": "角色 Ghost http://127.0.0.1:8098/missing",
                    "urls": {
                        "fullRender": "/render/missing.png",
                        "headRender": "/render/missing.png",
                    },
                }
            else:
                data = {"ok": True, "reply": f"executed:{cmd}"}
            resp = json.dumps(data).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)
            return

        if self.path == "/redirect-cmd":
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1/")
            self.end_headers()
            return

        self.send_response(404)
        self.end_headers()

    def do_GET(self):  # noqa: N802
        if self.path == "/render/ok.png":
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(TINY_PNG)))
            self.end_headers()
            self.wfile.write(TINY_PNG)
            return
        if self.path == "/render/text":
            data = b"not an image"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path == "/render/huge.png":
            payload = b"\x00" * (MAX_RENDER_IMAGE_BYTES + 128)
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        if self.path == "/render/redirect":
            self.send_response(302)
            self.send_header("Location", "/render/ok.png")
            self.end_headers()
            return
        self.send_response(404)
        self.end_headers()


class ConfigAndCommandTests(unittest.TestCase):
    def test_parse_settings_and_validate(self):
        cfg = parse_settings({
            "site_url": "https://skin.example.com/",
            "bot_api_secret": " abc123 ",
            "request_timeout": 999,
            "send_render_image": "false",
            "default_render_view": "HEAD",
            "allow_private_render_fetch": "true",
        })
        self.assertEqual(cfg.site_url, "https://skin.example.com")
        self.assertEqual(cfg.bot_api_secret, "abc123")
        self.assertEqual(cfg.request_timeout, 60)
        self.assertFalse(cfg.send_render_image)
        self.assertEqual(cfg.default_render_view, "head")
        self.assertTrue(cfg.allow_private_render_fetch)
        self.assertIsNone(cfg.validate())
        self.assertEqual(
            cfg.command_endpoint,
            "https://skin.example.com/api/plugins/wishingskin.bot-bridge/bot/command",
        )

    def test_invalid_settings_report_errors(self):
        self.assertIsNotNone(parse_settings({}).validate())
        self.assertIsNotNone(parse_settings({"site_url": "ftp://x", "bot_api_secret": "s"}).validate())
        self.assertIsNotNone(parse_settings({"site_url": "https://a.com", "bot_api_secret": ""}).validate())
        self.assertIsNotNone(
            parse_settings({"site_url": "https://a.com", "bot_api_secret": "s", "plugin_id": "../bad"}).validate()
        )

    def test_platform_mapping(self):
        for raw in ("aiocqhttp", "qq_official", "qq_official_webhook", "onebot", "onebot_v11", "QQ"):
            self.assertEqual(map_platform_name(raw), "qq")
        self.assertEqual(map_platform_name("discord"), "discord")
        self.assertEqual(map_platform_name("KOOK"), "kook")
        self.assertIsNone(map_platform_name("telegram"))
        self.assertIsNone(map_platform_name(""))

    def test_command_helpers(self):
        self.assertEqual(normalize_bind_code("abcd2345"), "ABCD2345")
        self.assertEqual(normalize_bind_code("  hjkmnP92 "), "HJKMNP92")
        for bad_code in (
            "ab!",
            "ABCD234",      # 7 chars
            "ABCD23456",    # 9 chars
            "ABCD0234",     # contains 0
            "ABCD1234",     # contains 1
            "ABCDI234",     # contains I
            "ABCDO234",     # contains O
            "ABCD\n2345",   # embedded newline
            "ＡＢＣＤ２３４５",  # fullwidth non-ASCII
        ):
            self.assertIsNone(normalize_bind_code(bad_code), msg=f"expected invalid bind code: {bad_code!r}")
        self.assertIsNone(CODE_RE.fullmatch("ABCD2345\n"))
        parsed, err = parse_render_args("Steve_01", "头像")
        self.assertIsNone(err)
        self.assertEqual(parsed.char_name, "Steve_01")
        self.assertEqual(parsed.view, "head")
        parsed2, err2 = parse_render_args("Alex", "", default_view="full")
        self.assertIsNone(err2)
        self.assertEqual(parsed2.view, "full")
        self.assertIsNotNone(parse_render_args("a", "")[1])
        self.assertIsNotNone(parse_render_args("Steve", "invalid")[1])
        self.assertIn("/ws bind", format_help_text())

    def test_resolve_render_url_and_redact(self):
        self.assertEqual(
            resolve_render_url("https://skin.example.com/", "/api/plugins/x/render/Steve"),
            "https://skin.example.com/api/plugins/x/render/Steve",
        )
        self.assertEqual(resolve_render_url("https://skin.example.com", "javascript:alert(1)"), "")
        self.assertEqual(redact_secret("token=abc123 failed", "abc123"), "token=*** failed")

    def test_is_public_display_url(self):
        for private_url in (
            "http://127.0.0.1:8098/api/plugins/wishingskin.render-card/body?name=Steve",
            "http://localhost:8098/body",
            "http://10.0.0.1/body",
            "http://100.64.0.1/body",
            "http://100.100.100.200/latest/meta-data/",
            "http://[::ffff:100.100.100.200]/latest/meta-data/",
            "http://wishingskin:8080/body",
            "http://[::1]:8098/body",
            "http://skin.local/body",
            "http://svc.internal/body",
            "",
        ):
            self.assertFalse(is_public_display_url(private_url), msg=f"expected non-public: {private_url}")
        self.assertTrue(
            is_public_display_url(
                "https://skin.example.com/api/plugins/wishingskin.render-card/body?name=Steve&scale=12"
            )
        )


class BridgeClientTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _BridgeHandler)
        cls.port = cls.server.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        _BridgeHandler.seen_payloads.clear()

    async def test_send_command_and_secret_redaction(self):
        ok_cfg = parse_settings({
            "site_url": self.base_url,
            "bot_api_secret": _BridgeHandler.secret,
        })
        client = BridgeClient(ok_cfg)
        try:
            res = await client.send_command(
                platform="qq",
                external_id="10001",
                external_name="Tester",
                command="checkin",
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["reply"], "executed:checkin")
            self.assertEqual(_BridgeHandler.seen_payloads[-1]["secret"], _BridgeHandler.secret)
        finally:
            await client.close()

        bad_secret = "wrong-secret-999"
        bad_client = BridgeClient(parse_settings({"site_url": self.base_url, "bot_api_secret": bad_secret}))
        try:
            with self.assertRaises(BridgeError) as ctx:
                await bad_client.send_command(
                    platform="qq",
                    external_id="10001",
                    external_name="Tester",
                    command="points",
                )
            self.assertEqual(ctx.exception.status, 401)
            for forbidden in (bad_secret, "401", "bad secret", "127.0.0.1"):
                self.assertNotIn(forbidden, ctx.exception.user_message)
            self.assertNotIn(bad_secret, ctx.exception.detail)
            self.assertIn("***", ctx.exception.detail)
        finally:
            await bad_client.close()

        # HTTP 500 hides upstream panic/internal host from user_message.
        client_500 = BridgeClient(ok_cfg)
        try:
            with self.assertRaises(BridgeError) as ctx500:
                await client_500.send_command(
                    platform="qq",
                    external_id="10001",
                    external_name="Tester",
                    command="fail500",
                )
            self.assertEqual(ctx500.exception.status, 500)
            for forbidden in ("500", "panic", "127.0.0.1", "5432"):
                self.assertNotIn(forbidden, ctx500.exception.user_message)
            self.assertIn("500", ctx500.exception.detail)
        finally:
            await client_500.close()

        # Connection refused hides host/port/errno/ssl from user_message.
        closed_client = BridgeClient(parse_settings({"site_url": "http://127.0.0.1:1", "bot_api_secret": "s"}))
        try:
            with self.assertRaises(BridgeError) as ctx_conn:
                await closed_client.send_command(
                    platform="qq",
                    external_id="10001",
                    external_name="Tester",
                    command="checkin",
                )
            for forbidden in ("127.0.0.1", ":1", "Connect", "ssl", "Errno"):
                self.assertNotIn(forbidden, ctx_conn.exception.user_message)
            self.assertTrue(bool(ctx_conn.exception.detail))
        finally:
            await closed_client.close()

    async def test_fetch_render_image_guards(self):
        client = BridgeClient(parse_settings({
            "site_url": self.base_url,
            "bot_api_secret": _BridgeHandler.secret,
            "allow_private_render_fetch": False,
        }))
        try:
            # Same-origin relative URL works even when allow_private_render_fetch is False.
            data = await client.fetch_render_image("/render/ok.png")
            self.assertEqual(data, TINY_PNG)

            # 404, non-image Content-Type, oversized (>8 MiB), redirect all sanitize user_message.
            for bad_path in ("/render/missing.png", "/render/text", "/render/huge.png", "/render/redirect"):
                with self.assertRaises(BridgeError) as ctx:
                    await client.fetch_render_image(bad_path)
                for forbidden in ("404", "169.254.169.254", "allow_private_render_fetch", "Content-Type"):
                    self.assertNotIn(forbidden, ctx.exception.user_message)

            # Cross-origin loopback rejected when allow_private_render_fetch is False.
            other_origin = "http://127.0.0.1:9/render.png"
            if self.port == 9:
                other_origin = "http://127.0.0.1:10/render.png"
            with self.assertRaises(BridgeError) as ctx_priv:
                await client.fetch_render_image(other_origin)
            for forbidden in ("127.0.0.1", "allow_private_render_fetch", "404"):
                self.assertNotIn(forbidden, ctx_priv.exception.user_message)

            # Link-local and cloud metadata (including IPv4-mapped IPv6) always blocked even when allow_private_render_fetch is True.
            priv_client = BridgeClient(parse_settings({
                "site_url": self.base_url,
                "bot_api_secret": _BridgeHandler.secret,
                "allow_private_render_fetch": True,
            }))
            try:
                for meta_url in (
                    "http://169.254.169.254/latest/meta-data/",
                    "http://100.100.100.200/latest/meta-data/",
                    "http://[::ffff:100.100.100.200]/latest/meta-data/",
                ):
                    with self.assertRaises(BridgeError) as ctx_meta:
                        await priv_client.fetch_render_image(meta_url)
                    for forbidden in ("169.254.169.254", "100.100.100.200", "allow_private_render_fetch", "Content-Type", "404"):
                        self.assertNotIn(forbidden, ctx_meta.exception.user_message)
            finally:
                await priv_client.close()

            # RFC 6598 CGNAT address blocked when allow_private_render_fetch is False.
            with self.assertRaises(BridgeError) as ctx_cgnat:
                await client.fetch_render_image("http://100.64.0.1/render.png")
            self.assertNotIn("100.64.0.1", ctx_cgnat.exception.user_message)
        finally:
            await client.close()

    async def test_aiohttp_chunked_read_and_hot_timeout(self):
        from wishing_skin import client as client_mod

        class _FakeContent:
            def __init__(self, chunks):
                self._chunks = list(chunks)
                self.yielded = 0

            async def iter_chunked(self, size):
                for ch in self._chunks:
                    self.yielded += 1
                    yield ch

        class _FakeResp:
            def __init__(self, status, chunks, headers=None):
                self.status = status
                self.content = _FakeContent(chunks)
                self.headers = headers or {}

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

        class _FakeTimeout:
            def __init__(self, total):
                self.total = total

        class _FakeAiohttp:
            ClientTimeout = _FakeTimeout

        class _FakeSession:
            def __init__(self, resp):
                self._resp = resp
                self.calls = []

            def post(self, url, **kwargs):
                self.calls.append(("post", url, kwargs))
                return self._resp

            def get(self, url, **kwargs):
                self.calls.append(("get", url, kwargs))
                return self._resp

        prev_aiohttp = client_mod.aiohttp
        client_mod.aiohttp = _FakeAiohttp
        try:
            # Multi-chunk JSON response is read completely and receives updated timeout.
            payload_bytes = json.dumps({"ok": True, "reply": "chunked-ok"}).encode("utf-8")
            chunks = [payload_bytes[:7], payload_bytes[7:19], payload_bytes[19:]]
            session = _FakeSession(_FakeResp(200, chunks))
            bc = BridgeClient(parse_settings({"site_url": self.base_url, "bot_api_secret": "s", "request_timeout": 12}))
            status, body = await bc._aiohttp_post_json(session, "https://skin.example.com/cmd", {"a": 1})
            self.assertEqual(status, 200)
            self.assertEqual(body, payload_bytes)
            self.assertEqual(session.calls[-1][2]["timeout"].total, 12)

            # Hot-reloaded request_timeout is forwarded immediately without recreating session.
            bc.update_settings(parse_settings({"site_url": self.base_url, "bot_api_secret": "s", "request_timeout": 42}))
            get_resp = _FakeResp(200, [b"abc", b"def"], headers={"Content-Type": "image/png"})
            session._resp = get_resp
            status, ctype, img = await bc._aiohttp_get_bytes(session, "https://skin.example.com/a.png", 10)
            self.assertEqual((status, ctype, img), (200, "image/png", b"abcdef"))
            self.assertEqual(session.calls[-1][2]["timeout"].total, 42)

            # Oversized chunked response fails immediately without draining trailing chunks.
            big_resp = _FakeResp(200, [b"x" * 6, b"y" * 6, b"z" * 6], headers={"Content-Type": "image/png"})
            session._resp = big_resp
            with self.assertRaises(BridgeError) as ctx_over:
                await bc._aiohttp_get_bytes(session, "https://skin.example.com/big.png", 10)
            self.assertEqual(ctx_over.exception.status, 200)
            self.assertEqual(big_resp.content.yielded, 2)

            post_big_resp = _FakeResp(200, [b"a" * (client_mod.MAX_COMMAND_RESPONSE_BYTES + 1), b"tail"])
            session._resp = post_big_resp
            with self.assertRaises(BridgeError) as ctx_post_over:
                await bc._aiohttp_post_json(session, "https://skin.example.com/cmd", {"a": 1})
            self.assertEqual(ctx_post_over.exception.status, 200)
            self.assertEqual(post_big_resp.content.yielded, 1)
        finally:
            client_mod.aiohttp = prev_aiohttp


class OfficialSpecAndPackagingTests(unittest.IsolatedAsyncioTestCase):
    def test_metadata_schema_and_main_source_follow_astrbot_v4(self):
        main_src = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertNotIn("from __future__ import annotations", main_src)
        tree = ast.parse(main_src)
        plugin_cls = next(
            (node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "WishingSkinPlugin"),
            None,
        )
        self.assertIsNotNone(plugin_cls)
        for dec in plugin_cls.decorator_list:
            dec_src = ast.unparse(dec)
            self.assertNotIn("register", dec_src)

        schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
        self.assertTrue(schema["bot_api_secret"]["secret"])
        self.assertTrue(schema["site_url"]["obvious_hint"])
        self.assertEqual(schema["default_render_view"]["options"], ["full", "head"])

        meta_text = (ROOT / "metadata.yaml").read_text(encoding="utf-8")
        for key in ("name:", "author:", "version:", "desc:", "astrbot_version:", "support_platforms:"):
            self.assertIn(key, meta_text)

    async def test_main_plugin_loads_with_astrbot_stub(self):
        # Build minimal fake astrbot package in sys.modules for smoke verification.
        astrbot_mod = types.ModuleType("astrbot")
        api_mod = types.ModuleType("astrbot.api")
        event_mod = types.ModuleType("astrbot.api.event")
        star_mod = types.ModuleType("astrbot.api.star")
        comp_mod = types.ModuleType("astrbot.api.message_components")

        class _Logger:
            def info(self, *args, **kwargs):
                pass

            def warning(self, *args, **kwargs):
                pass

        class _FakeFilter:
            pass

        class _Star:
            def __init__(self, context):
                self.context = context

        class _Plain:
            def __init__(self, text):
                self.text = text

        class _Image:
            def __init__(self, data):
                self.data = data

            @staticmethod
            def fromBytes(data):
                return _Image(data)

        class _FakeGroup:
            def __init__(self, fn):
                self.fn = fn

            def command(self, sub, alias=None):
                def _wrap(subfn):
                    return subfn
                return _wrap

        def _group(name, alias=None):
            return lambda fn: _FakeGroup(fn)

        _FakeFilter.command_group = staticmethod(_group)
        api_mod.AstrBotConfig = dict
        api_mod.logger = _Logger()
        event_mod.AstrMessageEvent = object
        event_mod.filter = _FakeFilter
        star_mod.Context = object
        star_mod.Star = _Star
        comp_mod.Plain = _Plain
        comp_mod.Image = _Image

        injected = {
            "astrbot": astrbot_mod,
            "astrbot.api": api_mod,
            "astrbot.api.event": event_mod,
            "astrbot.api.star": star_mod,
            "astrbot.api.message_components": comp_mod,
        }
        prev = {k: sys.modules.get(k) for k in injected}
        sys.modules.update(injected)
        try:
            spec = importlib.util.spec_from_file_location("ws_main_smoke", ROOT / "main.py")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)

            class _FakeEvent:
                def __init__(self):
                    self.stopped = False

                def stop_event(self):
                    self.stopped = True

                def get_platform_name(self):
                    return "aiocqhttp"

                def get_sender_id(self):
                    return "10001"

                def get_sender_name(self):
                    return "Steve"

                def plain_result(self, text):
                    return ("plain", text)

                def chain_result(self, chain):
                    return ("chain", chain)

            plugin = mod.WishingSkinPlugin(object(), {"site_url": "", "bot_api_secret": ""})
            await plugin.initialize()
            ev = _FakeEvent()
            results = [item async for item in plugin.cmd_help(ev)]
            self.assertTrue(ev.stopped)
            self.assertEqual(results[0][0], "plain")
            self.assertIn("/ws bind", results[0][1])

            # cmd_render success sends chain [Plain, Image] without leaking loopback URL.
            server = ThreadingHTTPServer(("127.0.0.1", 0), _BridgeHandler)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                live_plugin = mod.WishingSkinPlugin(
                    object(),
                    {
                        "site_url": f"http://127.0.0.1:{port}",
                        "bot_api_secret": _BridgeHandler.secret,
                        "send_render_image": True,
                    },
                )
                await live_plugin.initialize()
                ev_ok = _FakeEvent()
                res_ok = [item async for item in live_plugin.cmd_render(ev_ok, "Steve", "full")]
                self.assertEqual(res_ok[0][0], "chain")
                plain_part, img_part = res_ok[0][1]
                self.assertNotIn("127.0.0.1", plain_part.text)
                self.assertEqual(img_part.data, TINY_PNG)

                # cmd_render 404 fallback omits HTTP 404 and loopback URL.
                async def _mock_render_404(event, command, args=None):
                    return {
                        "ok": True,
                        "character": {"name": "Ghost", "model": "default"},
                        "urls": {"fullRender": "/render/missing.png", "headRender": "/render/missing.png"},
                    }

                live_plugin._invoke_bridge = _mock_render_404
                ev_404 = _FakeEvent()
                res_404 = [item async for item in live_plugin.cmd_render(ev_404, "Ghost", "full")]
                self.assertEqual(res_404[0][0], "plain")
                self.assertNotIn("404", res_404[0][1])
                self.assertNotIn("127.0.0.1", res_404[0][1])
                await live_plugin.terminate()
            finally:
                server.shutdown()
                server.server_close()

            await plugin.terminate()
        finally:
            for k, old in prev.items():
                if old is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = old

    def test_package_zip_uses_posix_paths_and_excludes_dev_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = build_zip(Path(tmp) / "astrbot_plugin_wishing_skin.zip", ROOT)
            self.assertTrue(out.is_file())
            with zipfile.ZipFile(out, "r") as zf:
                names = zf.namelist()
            self.assertTrue(all("\\" not in n for n in names))
            self.assertIn("astrbot_plugin_wishing_skin/main.py", names)
            self.assertIn("astrbot_plugin_wishing_skin/metadata.yaml", names)
            self.assertIn("astrbot_plugin_wishing_skin/_conf_schema.json", names)
            self.assertIn("astrbot_plugin_wishing_skin/wishing_skin/client.py", names)
            self.assertIn("astrbot_plugin_wishing_skin/LICENSE", names)
            self.assertIn("astrbot_plugin_wishing_skin/NOTICE", names)
            self.assertFalse(any("tests/" in n or "scripts/" in n or ".github/" in n or "__pycache__" in n for n in names))


if __name__ == "__main__":
    unittest.main()
