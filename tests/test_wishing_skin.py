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
    redact_secret,
    resolve_render_url,
)
from wishing_skin.commands import format_help_text, normalize_bind_code, parse_render_args  # noqa: E402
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
            if cmd == "render":
                data = {
                    "ok": True,
                    "reply": "角色 Steve 渲染图",
                    "urls": {
                        "fullRender": "/render/ok.png",
                        "headRender": "/render/head.png",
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
        for raw in ("aiocqhttp", "qq_official", "qq_official_webhook", "snowluma", "napcat", "QQ"):
            self.assertEqual(map_platform_name(raw), "qq")
        self.assertEqual(map_platform_name("discord"), "discord")
        self.assertEqual(map_platform_name("KOOK"), "kook")
        self.assertIsNone(map_platform_name("telegram"))
        self.assertIsNone(map_platform_name(""))

    def test_command_helpers(self):
        self.assertEqual(normalize_bind_code("abcd2345"), "ABCD2345")
        self.assertIsNone(normalize_bind_code("ab!"))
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
            self.assertNotIn(bad_secret, str(ctx.exception))
            self.assertIn("***", str(ctx.exception))
        finally:
            await bad_client.close()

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

            # Non-image Content-Type rejected.
            with self.assertRaises(BridgeError):
                await client.fetch_render_image("/render/text")

            # Oversized payload (>8 MiB) rejected.
            with self.assertRaises(BridgeError):
                await client.fetch_render_image("/render/huge.png")

            # Redirect rejected.
            with self.assertRaises(BridgeError):
                await client.fetch_render_image("/render/redirect")

            # Cross-origin loopback rejected when allow_private_render_fetch is False.
            other_origin = "http://127.0.0.1:9/render.png"
            if self.port == 9:
                other_origin = "http://127.0.0.1:10/render.png"
            with self.assertRaises(BridgeError):
                await client.fetch_render_image(other_origin)

            # Link-local metadata always blocked even when allow_private_render_fetch is True.
            priv_client = BridgeClient(parse_settings({
                "site_url": self.base_url,
                "bot_api_secret": _BridgeHandler.secret,
                "allow_private_render_fetch": True,
            }))
            try:
                with self.assertRaises(BridgeError):
                    await priv_client.fetch_render_image("http://169.254.169.254/latest/meta-data/")
            finally:
                await priv_client.close()
        finally:
            await client.close()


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
            self.assertFalse(any("tests/" in n or "scripts/" in n or "__pycache__" in n for n in names))


if __name__ == "__main__":
    unittest.main()
