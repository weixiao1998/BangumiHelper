# 开发指南

## Docker 开发/测试模式

`docker-compose.dev.yml` **只新增** `frontend-dev`、`backend-dev` 两个开发服务，不改写生产服务；它与生产共用同一个 Compose 项目、`bangumi-network`、MySQL 服务/数据库、`backend-data` 卷和 `.env`，不创建独立数据库或网络。

```bash
# 当前目录：/root/BangumiHelper
# 生产照常运行（不要停）
docker compose -f docker-compose.yml up -d --build

# 首次或依赖变更时：构建一次开发镜像并启动测试容器
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build backend-dev frontend-dev

# 之后再次启动测试容器（改源码无需任何重建命令，热重载自动生效）
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d backend-dev frontend-dev

# 实时看测试日志
docker compose -f docker-compose.yml -f docker-compose.dev.yml logs -f frontend-dev backend-dev

# 只停测试容器（生产容器保持运行）
docker compose -f docker-compose.yml -f docker-compose.dev.yml stop frontend-dev backend-dev
```

### 端口约定（都在宿主机回环 127.0.0.1，公网不可达）

| 服务 | 宿主机端口 | 容器内端口 | 用途 |
|---|---:|---:|---|
| 生产前端 `frontend` | `10080` | `80`（Caddy 静态文件 + `/api` 代理） | 宿主机 Caddy 的 `reverse_proxy 127.0.0.1:10080` 指向这里 |
| 测试前端 `frontend-dev` | `25173` | `25173`（Vite dev server + HMR） | 浏览器访问测试页面；Caddy 不指向它 |
| 测试后端 `backend-dev` | `28000` | `28000`（uvicorn `--reload`） | 直接调试 API / `/docs`；前端请求经容器网络转发 |
| 生产数据库 `db` | `13306` | `3306` | 仅管理调试用，不要暴露公网 |

- 后端开发容器挂载 `backend/app`、`migrations`、`alembic.ini`、`migrate.sh`，`uvicorn --reload` 自动重载。
- 前端开发容器挂载 `frontend`，Vite HMR 自动更新；其依赖在命名卷 `frontend-dev-node-modules` 中，与生产静态镜像无关。
- 前端 API 代理通过 `API_PROXY_TARGET=http://backend-dev:28000` 指向测试后端；测试前端通过共享的 `bangumi-network` 访问测试后端。
- **测试后端共享生产 MySQL 和 backend-data 卷**，测试请求会直接修改生产数据；不要在生产流量高峰做破坏性测试。测试容器设置了 `SCHEDULER_ENABLED=false`，避免第二个后端重复执行定时抓取；生产容器默认仍启用。
- 依赖变更（`backend/pyproject.toml`、`backend/uv.lock`、`frontend/package.json`、`frontend/pnpm-lock.yaml`）才需要重新 `up -d --build backend-dev frontend-dev`；只改源码不需要重建镜像。
- 远程服务器访问测试页面：在本机建立 `ssh -L 25173:127.0.0.1:25173 -L 28000:127.0.0.1:28000 hk99_debian`，浏览器打开 `http://localhost:25173`，API 文档 `http://localhost:28000/docs`。
- 只删测试容器可执行 `docker compose -f docker-compose.yml -f docker-compose.dev.yml rm -sf frontend-dev backend-dev`；不要执行不带服务名的 `down`，否则生产也会停。测试依赖卷可单独 `docker volume rm bangumihelper_frontend-dev-node-modules` 后重建。

> 生产部署只使用 `docker compose -f docker-compose.yml ...`，见 [deployment.md](deployment.md)。

## 本地开发（无 Docker）

> 端口说明：下面是在开发工作站直接运行时使用的端口（FastAPI 18000、Vite 25173，后者来自 `vite.config.ts`）；它们不是服务器上 Docker 栈的宿主机映射。服务器上的 Docker 测试入口是 25173（前端）和 28000（后端），生产入口只有 Caddy 公网 80/443 -> 宿主机回环 10080。

适用于 IDE 断点调试、需要原生运行环境的场景。需自行安装 Python 3.14、Node.js **26**（当前 LTS，见仓库根 `.nvmrc`，`nvm use` 即可）、pnpm（版本跟随 `frontend/package.json` 的 `packageManager`，当前 12.18.0）。

### 后端

```bash
cd backend

# 创建虚拟环境并安装依赖（使用 uv）
uv venv --python 3.14
source .venv/bin/activate  # Linux/macOS
uv sync --extra dev

# 配置环境变量
export SECRET_KEY="your-secret-key"
# 数据库：本地开发需先启动 MySQL（或连接容器 db，把 DB_HOST 改为 127.0.0.1）
export DB_TYPE=mysql
export DB_HOST=127.0.0.1
export DB_USER=bangumi
export DB_PASSWORD=bangumi
export DB_NAME=bangumi

# 启动服务（端口需与前端代理一致，默认 18000）
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 18000
```

### 前端

```bash
cd frontend

# 安装 pnpm：版本以 frontend/package.json 的 packageManager 为准（当前 12.18.0）
npm install -g pnpm@12.18.0

# 安装依赖
pnpm install

# 启动开发服务器（:25173，代理 /api 到 http://localhost:18000）
pnpm dev
```

> 前端 API 代理目标可通过 `API_PROXY_TARGET` 环境变量覆盖（见 `vite.config.ts`）。

## 新增数据源检查清单

1. 在 `services/data_sources/` 下新建文件，继承 `BaseDataSource`
2. 实现抽象方法：
   - `fetch_bangumi_calendar` - 获取番剧日历
   - `fetch_single_bangumi` - 获取单个番剧详情
   - `fetch_episode_of_bangumi` - 获取番剧剧集列表
   - `search_by_keyword` - 按关键词搜索
   - 可选覆盖 `fetch_bangumi_update_signal`（默认复用 `fetch_single_bangumi` 的
     `updatedAt`/`source_updated_at`）——停更番定期复查时只调用它判断是否有更新，不拉全量剧集
3. 时间解析：使用 `beijing_to_utc()` 将数据源时间转为 UTC（如果数据源是北京时间）
   - 蜜柑公开 API v1 的 `startDate`/`updatedAt`/`publishedAt` 是不带偏移的 **UTC** 字符串，
     必须用 `parse_utc_datetime()` 直接按 UTC 解析，不能再套 `beijing_to_utc()`；
   - 季度列表按 `hasMore` 翻页取全；旧 `search_by_keyword` 固定 `page=1&pageSize=100`，
     搜索页单集资源走 `search_episodes` 按 `page/pageSize(20–30)/hasMore` 分页；网络/超时/非 2xx
     抛 `DataSourceError`（API 层统一返回 502）。
   - `GET /api/bangumi/search` 的 `mode` 默认 `episode` 只保证旧调用不传 mode 时的默认模式语义，
     响应统一为新版 envelope，不再返回旧裸数组 `SearchResult`。
4. 在 `services/data_sources/__init__.py` 的 `DATA_SOURCES` 字典中注册
5. 如需新数据库字段：创建 Alembic 迁移
   ```bash
   alembic revision --autogenerate -m "description"
   bash migrate.sh upgrade
   ```
6. 更新 `schemas/schemas.py` 如需新 schema

## 番剧/剧集刷新

- 手动季度刷新：`POST /api/bangumi/refresh?year=YYYY&season=春|夏|秋|冬`（管理员专用；`year`/`season`
  要么同时提供、要么都不提供以兼容全量刷新；`AnimeSeason` 校验季节与年份范围）。与定时日历刷新共用进程内
  `calendar_refresh_lock`，同一时间只允许一个日历刷新在跑，冲突时接口返回 409。
- 剧集定时刷新：活跃番剧按自适应间隔（1h–12h）每轮最多刷新 20 个；停更（最近一集 >15 天）不是永久跳过，
  而是每 24h 复查（每轮最多 10 个）并先请求轻量更新信号。仅当上游 `updatedAt` 与本地
  `source_updated_at` 不同、本地时间戳晚于 `last_episode_check_at` 或本地无剧集时才拉取剧集；
  无变化只记录检查结果，异常回滚且不推进检查时间（不做 429/5xx/超时退避）。

## RSS feed 与窗口语义

投放方式只有 RSS：服务端生成 feed，用户自己的下载器按间隔拉取。因此服务端**不保存**下载器
地址/凭据，也没有"服务器直推"的接口（原因见 [订阅/自动下载重构设计](auto-download-redesign.md)）。

- 构造逻辑集中在 `services/rss_feed.py`，两个入口复用它：
  - `GET /api/rss/group/{group_id}?token=` 组 feed（主入口）
  - `GET /api/rss/user/{user_id}?token=` 用户级「全部订阅」聚合 feed
  - **没有**单订阅 feed，也没有 `/api/downloaders/rss/...` 旧路径
- **窗口语义（重要）**：`days`（默认 60）在 SQL 层截取时间范围；`limit`（默认 100）必须在
  **过滤/去重之后**于 Python 侧截断。过滤条件（字幕组/关键词/语言/集数/正则）只能在 Python 判定，
  若把 LIMIT 下推到 SQL，最新的若干集若不匹配过滤条件就会吃掉整个窗口，导致 feed
  "明明有命中却返回空"（实测出现过）。`tests/test_rss_feed.py` 锁住了这一点。
- `unique_id = episode-{id}` 必须保持稳定：客户端据此去重，避免同一集重复下载。
- **条目 `<link>` 必须是给人看的页面，种子只走 `<enclosure>`**（与蜜柑 RSS 一致）：
  `<link>` 指向站内落地页 `/episode/{id}`（`views/EpisodeDetail.vue`，数据来自免认证的
  `GET /api/bangumi/episodes/{id}`）。历史 bug：把种子/磁力塞进 `<link>`，在 RSS 阅读器里
  点条目标题会直接开始下载 .torrent。例外：该集只有磁力、没有种子文件时 `<link>` 退回
  magnet（`<enclosure>` 的 `type` 只能是种子，磁力无处可放，否则条目没有任何可下载地址）。
- **频道图标走 channel `<image>`**：`feedgenerator` 不输出 `<image>`，由
  `services/rss_feed.py` 的 `_FeedWithImage` 补上，url 为 `{base}/feed-icon.png`
  （144×144，`frontend/public/feed-icon.png`；同目录还有 `favicon.ico` 兜底）。阅读器只认
  `<image>`，不会去抓 channel `<link>` 页面的 favicon，缺它就只能显示通用 RSS 图标。
- 落地页免认证，是因为用户可能在任意设备/阅读器里打开链接，逐条要求登录会显得 feed 坏了；
  该接口只返回数据源公开的剧集字段 + 番剧名称/封面，不含用户数据。
- 同一番剧可存在于多个组：用户级聚合 feed 用 `collect_feed_entries()` 按 episode id 去重；
  一集只要被任一有效订阅命中就输出。
- 暂停语义：
  - `subscription_groups.status = 0`：组 feed 返回 404；用户级聚合 feed 跳过该组；
  - `subscriptions.status = 0`：组 feed 与用户级聚合 feed 都跳过该订阅。
- token 为两级：用户级 `users.rss_token` 与组级 `subscription_groups.rss_token`，均可用
  `secrets.token_hex(32)` 重置。

## 过滤规则

一个订阅任一时刻只有一份生效规则，由 `subscriptions.filter_mode` 决定：

- `inherit`（默认）→ 所属订阅组的组默认规则 `SubscriptionGroup`
- `custom` → 订阅自身的 `BangumiFilter`

两者**互斥、不叠加，也不做字段级混搭**。相关约定：

- 判定只在 `app/core/filter_utils.py` 实现一处：`select_filter()` 选规则、`filter_episodes()` 过滤。
  **不要在前端再写一份**——历史上详情页复制过一份，导致"页面说会下载、RSS 里没有"。
  前端需要命中结果时用 `GET /api/subscriptions/{id}/filtering`。
- **空规则（无条件）= 不过滤**：允许 `custom` + 无条件，`select_filter()` 会把空规则当作 `None`，
  `describe_source()` 返回 `none`（前端据此不显示"已过滤"）。新建规则自动切 `custom`，
  删除规则回落 `inherit`；`inherit` 模式下订阅自身的规则保留但停用。
- 组规则字段与 `BangumiFilter` 必须保持一致（含 `language`），便于共用判定函数。

## 时间处理规范

- 后端统一使用 UTC 时间存储和传输
- 数据源解析时间后，使用 `app/core/utils.py` 中的工具函数转换：
  - `utc_now()` - 获取当前 UTC 时间
  - `beijing_to_utc(dt)` - 北京时间转 UTC
  - `parse_utc_datetime(value)` - 蜜柑 API 的无偏移 UTC 时间字符串 -> UTC（不做二次时区转换）
- 当前番剧季度（`current_anime_season` 与前端 Calendar）统一按北京时间 `Asia/Shanghai` 计算
- 前端使用 `dayjs.utc(time).local().format()` 转为用户本地时间显示
