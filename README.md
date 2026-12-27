# WishingSkin AstrBot v4 桥接插件 (`astrbot_plugin_wishing_skin`)

<p>
  <a href="https://github.com/WishingSkin/astrbot_plugin_wishing_skin/releases"><img src="https://img.shields.io/github/v/release/WishingSkin/astrbot_plugin_wishing_skin" alt="Release" /></a>
  <a href="https://github.com/WishingSkin/astrbot_plugin_wishing_skin/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/WishingSkin/astrbot_plugin_wishing_skin/ci.yml?label=CI" alt="CI" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache--2.0-blue" alt="License: Apache-2.0" /></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/AstrBot-v4-7B61FF" alt="AstrBot v4" />
</p>

面向 **AstrBot v4**（`>=4.16.0,<5.0.0`）官方插件规范编写的独立桥接插件，用于对接 WishingSkin 站点内置的 `wishingskin.bot-bridge` 插件。

- **遵循 AstrBot v4 官方规范**：不使用已废弃的 `@register` 装饰器，使用 `Star` 自动发现、`@filter.command_group` 指令组、`AstrBotConfig` 与 `_conf_schema.json`（含 `secret`、`obvious_hint`、`options`）。运行环境要求 **Python 3.10+**。
- **多平台一等支持**：安装、打包、路径与测试命令同时覆盖 **Linux / Docker**（生产推荐）、**macOS** 与 **Windows**。
- **安全边界**：`bot_api_secret` 掩码存储且错误/日志自动脱敏；默认拦截重定向；渲染图仅允许与 `site_url` 同源或公网地址（除非显式开启 `allow_private_render_fetch`），链路本地与云元数据地址（如 `169.254.169.254`）始终拦截，体积上限 `8 MiB`。

## 支持的聊天平台

| AstrBot 适配器 | 映射平台标识 | 说明 |
| --- | --- | --- |
| `aiocqhttp` | `qq` | 标准 OneBot v11 协议（反向 / 正向 WebSocket，兼容任意符合 OneBot v11 规范的实现） |
| `qq_official` / `qq_official_webhook` | `qq` | QQ 官方机器人 |
| `discord` | `discord` | Discord 机器人 |
| `kook` | `kook` | KOOK 机器人 |

## 支持指令

主指令组为 `/ws`，别名 `/皮肤站`（在 AstrBot 内使用 `/ws` 前缀避免与其它签到/帮助插件冲突）：

| 指令 | 别名 | 说明 |
| --- | --- | --- |
| `/ws bind <绑定码>` | `/ws 绑定` | 使用站点「工具箱 → 群聊机器人绑定」生成的 8 位一次性绑定码关联账号 |
| `/ws checkin` | `/ws 签到` | 每日签到（与网页端共享原子防重锁） |
| `/ws points` | `/ws 积分` | 查询当前积分与角色数 |
| `/ws profile` | `/ws 资料` / `/ws me` | 查看账号摘要（不暴露邮箱等隐私字段） |
| `/ws render <角色名> [full\|head]` | `/ws 立绘` / `/ws 渲染` | 查询角色 3D 全身或头像渲染图并尝试直发图片（失败自动降级纯文本链接） |
| `/ws unbind` | `/ws 解绑` | 解除当前群聊账号绑定 |
| `/ws help` | `/ws 帮助` | 查看帮助说明 |

> 提示：所有 `/ws` 子指令在响应时都会调用 `event.stop_event()`，避免包含一次性绑定码的消息继续被转发给大模型或其它插件。

## 安装方式

### 方式一：AstrBot WebUI 通过 GitHub 地址直接安装（推荐）

登录 AstrBot WebUI → **插件管理** → **从 GitHub 安装**，填入仓库地址：

```text
https://github.com/WishingSkin/astrbot_plugin_wishing_skin
```

### 方式二：AstrBot WebUI 上传 ZIP（全平台通用）

1. 直接从 [GitHub Releases](https://github.com/WishingSkin/astrbot_plugin_wishing_skin/releases) 下载 `astrbot_plugin_wishing_skin.zip`（附 `SHA256SUMS.txt`），或在源码目录自行打包：
   - **Linux / macOS**：
     ```bash
     python3 scripts/package.py
     ```
   - **Windows（PowerShell）**：
     ```powershell
     python scripts/package.py
     ```
2. 登录 AstrBot WebUI → **插件管理** → **上传插件压缩包** → 选择 `astrbot_plugin_wishing_skin.zip`。
3. 启用后在插件配置面板填写参数（见下文「配置项」）。

### 方式三：放入 AstrBot `data/plugins/` 目录

- **Linux（Docker / 宿主机部署，生产推荐）**：
  ```bash
  # 将仓库复制或挂载至 AstrBot 数据卷内的 plugins 目录
  cp -r astrbot_plugin_wishing_skin /path/to/astrbot/data/plugins/astrbot_plugin_wishing_skin
  # 如使用 Docker Compose 且宿主运行 AstrBot 容器，重启容器或直接在 WebUI 重载插件
  docker restart astrbot
  ```
- **macOS**：
  ```bash
  cp -r astrbot_plugin_wishing_skin /path/to/astrbot/data/plugins/astrbot_plugin_wishing_skin
  ```
- **Windows（PowerShell）**：
  ```powershell
  Copy-Item -Recurse .\astrbot_plugin_wishing_skin "$env:ASTRBOT_DIR\data\plugins\astrbot_plugin_wishing_skin"
  ```

## 配置项（`_conf_schema.json`）

| 字段 | 默认值 | 说明 |
| --- | --- | --- |
| `site_url` | `""` | WishingSkin 站点根地址（不含末尾斜杠），如 `https://skin.example.com` |
| `bot_api_secret` | `""` | 必须与 WishingSkin 后台「插件管理 → 群聊机器人桥接」中的 `bot_api_secret` 一致（WebUI 中掩码显示） |
| `plugin_id` | `"wishingskin.bot-bridge"` | 桥接插件 ID，默认无需修改 |
| `request_timeout` | `15` | HTTP 请求超时秒数（`5–60`） |
| `send_render_image` | `true` | `/ws render` 是否拉取 PNG 直接发图（关闭或失败时保留纯文本链接） |
| `default_render_view` | `"full"` | 默认立绘视角：`full`（全身）或 `head`（头像） |
| `allow_private_render_fetch` | `false` | 是否允许从非同源内网/回环地址拉取渲染图；同源 `site_url` 始终允许，链路本地与云元数据 IP 始终拦截 |

### Docker 网络注意事项

当 AstrBot 运行在 Docker 容器中时，`http://127.0.0.1:8080` 指向容器自身而非宿主机：
- 与 WishingSkin 在同一 Docker 网络：填写服务名，如 `http://wishingskin:8080`。
- WishingSkin 在宿主机：填写 `http://host.docker.internal:8080`（Linux Docker 需添加 `--add-host=host.docker.internal:host-gateway`）或使用站点公网 HTTPS 地址。

## OneBot v11 + AstrBot 联调清单

本插件仅调用 AstrBot 通用消息平台接口（`aiocqhttp` 等标准适配器），不依赖任何特定协议端私有接口，适用于任意符合 OneBot v11 规范的实现。

1. **连接适配器**：在 AstrBot WebUI「消息平台」启用 **OneBot v11 (`aiocqhttp`)** 反向 WebSocket（默认端口 `6199`），在 OneBot v11 实现侧配置反向 WS 指向 `ws://<AstrBot地址>:6199/ws`（若设 `access_token` 两端保持一致），确认日志出现 `aiocqhttp(OneBot v11) adapter connected.`。
2. **配置双向密钥**：在 WishingSkin 后台「群聊机器人桥接」设置 `bot_api_secret`（可选同时配置 OneBot v11 HTTP API 推送地址与群号）；在 AstrBot 插件面板填入相同的 `site_url` 与 `bot_api_secret`。
3. **验证流程**：
   - 在 WishingSkin「工具箱 → 群聊机器人绑定」生成 8 位绑定码；
   - 群聊/私聊发送 `/ws bind <绑定码>`（或 `/皮肤站 绑定 <绑定码>`）；
   - 依次测试 `/ws checkin`、`/ws points`、`/ws profile`、`/ws render <角色名>`、`/ws render <角色名> head`、`/ws unbind`。

## 本地测试

无第三方依赖，使用 Python 标准库 `unittest` 即可运行：

- **Linux / macOS**：
  ```bash
  python3 -m unittest discover -s tests -v
  python3 scripts/package.py
  ```
- **Windows（PowerShell）**：
  ```powershell
  python -m unittest discover -s tests -v
  python scripts/package.py
  ```

## 授权协议

`astrbot_plugin_wishing_skin` 的源代码采用 [Apache License 2.0](./LICENSE) 协议开源（Copyright (c) 2026 Kyan (Kyanetwork)）。

- **署名要求**：再分发或基于本项目进行修改时，请保留 [`NOTICE`](./NOTICE) 文件。
- **品牌与核心资产**：WishingSkin 项目名称、Logo 及官方品牌资产不包含在 Apache-2.0 授权范围内，详见 [`ASSET-POLICY.md`](https://github.com/WishingSkin/WishingSkin/blob/master/ASSET-POLICY.md)。
