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
   - 季度列表按 `hasMore` 翻页取全但有硬上限（20 页）；旧 `search_by_keyword` 固定 `page=1&pageSize=100`，
     搜索页单集资源走 `search_episodes` 按 `page/pageSize(20–30)/hasMore` 分页；网络/超时/非 2xx
     抛 `DataSourceError`（API 层统一返回 502）。
   - 剧集列表接口 `GET /api/bangumi/{id}/episodes?max_page=` 限制 `1..50`（默认 3，越界 422）；
     数据源内部 `fetch_episode_of_bangumi` 也会钳制到 1..50 页，避免上游异常 `hasMore` 或极大
     `max_page` 造成无界请求。需要让剧集定时任务识别第 3 页 `has_more`/历史回填游标的数据源，
     可额外实现 `fetch_episode_page(bangumi_id, page, page_size)`，返回
     `EpisodePage(items, page, page_size, total, has_more)`；蜜柑已实现，未实现的数据源继续走
     现有 `fetch_episode_of_bangumi(max_page=3)` 兼容路径。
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
  `calendar_refresh_lock`，同一时间只允许一个日历刷新在跑，占用时接口返回 409；自动任务遇到锁冲突会排队
  等待，不会静默跳过整轮，手动刷新释放锁后即可继续使用。
- **自动季度刷新与覆盖范围**：
  - 当前季（Asia/Shanghai）保持每小时自动刷新；启动时立即刷新一次，并在启动 + 每 24h 批量刷新最近
    4 个旧季度（按实际播出顺序 冬→春→夏→秋 倒推，例如 2027 冬 → 2026 秋、2026 夏、2026 春、2026 冬）。
    每个旧季单独调用 `fetch_and_save_bangumi`，复用相同的 `fetch_bangumi_calendar` 分页硬上限与幂等
    upsert，不新增外部 API、不删除既有 seasons。当前季任务仍为 1h，旧季不会被改造成每小时刷新。
  - 进程内 `_calendar_refresh_coverage` 按 `(data_source, year, season)` 记录最近一次真实成功的刷新时间
    与本次返回的 keyword 覆盖范围；覆盖 TTL 为 24h。失败只记录 `failed_at`、不更新成功时间且立即使旧
    覆盖失效。管理员手动指定季刷新成功/失败也更新同一覆盖记录（全量刷新不指定季，不改变季度覆盖）。
  - 选择不新增 DB 字段/migration 017：单个 uvicorn 进程内已用进程锁串行刷新；覆盖状态只是减少请求的
    优化提示，进程重启或记录缺失时只会在启动刷新完成前保守地走逐部详情检查，不会丢数据或误删季度关联。
- **日历信号驱动待同步**：定时当前季、最近 4 旧季批量刷新与管理员手动指定季刷新都复用
  `fetch_and_save_bangumi`；
  upsert 时直接用本次 API 已返回的 `updatedAt` 与旧 `source_updated_at` 比较，不额外请求详情：
  新番、首次非空 `updatedAt`、`updatedAt` 变为新时间→持久化写入 `episode_sync_pending_at`（存该
  `updatedAt` 作为待办与“最新变化优先”排序键）；`updatedAt` 清空→撤销待同步并写回
  `source_updated_at=None`；不变→不重复标记（已有待同步标记也不会被误清）。所有字段来自 migration 016，
  仅内部调度用，不进入公开响应。管理员批量/历史季刷新即使产生大量待同步标记，也按预算排队消费。
  `updatedAt` 链路在蜜柑解析（`_parse_bangumi_info`）、upsert 写入与 scheduler 比较/停更信号判断处
  统一调用 `normalize_utc_second()` 截断到整秒：MySQL `DATETIME(0)` 存不下微秒，若直接比较
  `.999999` 与整秒会让未变化番剧每小时重复标 pending 并占满预算，停更复查也会反复误判为更新。
- **剧集定时刷新**（整轮严格串行并发 1，每部/每页后 2s 节流）：
  - 会话与回滚隔离：发现/分类用一个短生命周期只读 session 并复制候选项普通值（不持有 ORM 对象）；
    每个番剧的处理使用独立 AsyncSession 按 ID 重新加载 Bangumi+episodes+seasons。任一子项上游异常
    触发 `rollback()` 只会 expire 该独立 session 的对象，下一次循环重新查询，不会在 try 外触发
    `MissingGreenlet` 或让整轮中止。
  - 待同步项优先：每轮最多 10 部，按 `episode_sync_pending_at` 倒序，直接拉前 3 页（不再额外请求
    详情信号）；成功后用条件 `UPDATE bangumi SET episode_sync_pending_at=NULL, ... WHERE id=:id AND
    episode_sync_pending_at=:读取旧值` 原子清理并推进 `last_episode_check_at`/自适应 CD/回填游标。
    若抓取期间日历/手动刷新写入了更新的 T2，条件不命中（`rowcount=0`），保留新标记并仍提交本次
    剧集 upsert，下一轮继续消费 T2；失败回滚且保留原标记。
  - 覆盖季度优先：被最近一次成功刷新覆盖的番剧若已有 `source_updated_at` 信号，以批量刷新 +
    `episode_sync_pending_at` 为主，不再逐部请求详情 `updatedAt`（包括停更队列）。当前季覆盖复用现有
    24h 全量兜底（每轮活跃预算 ≤9 部）；最近 4 旧季覆盖的日级批量刷新本身就是低频兜底，不再逐部
    拉取，只有批量刷新出现 updatedAt 变化后续 pending 才拉 3 页。若 `updatedAt` 始终为空（未开播/
    无资源），覆盖期内不例行拉 3 页，等批量刷新出现非空 `updatedAt` 写入 pending 后再处理。覆盖失败、
    过期或不在本次刷新返回范围（keyword 不命中）时自动退回下方的活跃/停更逻辑。
  - 活跃兜底：未被覆盖的活跃番保留 1h–12h 自适应 CD（每轮另限 9 部，避免被待同步队列饿死）；当前季
    覆盖番的 24h 全量兜底也占用同一活跃预算。进程重启或覆盖记录缺失时只会保守退回本路径。
  - 停更复查：最近一集发表时间 >15 天仍不永久跳过；按停更时长分级复查轻量详情信号（基于最新剧集
    时间而非上次检查时间）：>15 且 ≤30 天 24h、>30 且 ≤90 天 3 天、>90 且 ≤365 天 7 天、>365 天
    30 天（边界只在超过阈值时升级）。最久未检查优先，每轮最多 10 部；只有上游 `updatedAt` 与本地不同、
    本地 `source_updated_at` 晚于 `last_episode_check_at` 或本地无剧集时才拉前 3 页；无变化只推进检查
    时间；异常回滚且不推进（不做 429/5xx/超时退避）。
  - 长番历史回填：一次最新同步仍取前 3 页；若第 3 页 `has_more=true` 且本地历史明显不完整（首次无
    剧集或已知 `total` > 本地覆盖数），建立持久化游标 `episode_backfill_next_page=4`。回填为低优先级
    独立预算：每轮最多 2 部/2 页（每部每轮 1 页）、严格串行 2s，按页号单调推进以应对最新页滚动造成
    的页号漂移，写入按标题幂等且只补缺失种子/磁力，不覆盖既有 Episode id/链接（RSS GUID 稳定）。
    到第 50 页（约 5000 条）或 `has_more=false` 停止；`total > 5000` 时持久化
    `episode_backfill_capped_total` 并打告警，之后不再自动重排避免反复从第 4 页重启。
- 整轮最坏请求预算：待同步 10×3 + 活跃兜底 9×3 + 停更 10×(1 信号+3 页) + 回填 2 页 = **99**，
  不超过旧策略 20×3+10×(1+3)=100；覆盖季度只会减少详情/例行剧集请求，不增加单轮预算。待同步/
  活跃/停更/回填四类预算互相独立，回填排在最后，不会阻塞当前季及时更新或待同步项。
- 刷新过程中获取的 data source 一律在 `finally` 关闭，fetch/save 抛异常也不会泄漏连接；
  `refresh_episodes` 逐个关闭，单个 close 失败不影响其余 source。
- 调度器真实 AsyncSession 行为（rollback expire 后后续队列继续、并发 pending 条件清理）由
  `tests/test_scheduler_db.py` 使用 SQLite/aiosqlite（dev extra）覆盖；生产仍使用 MySQL。

## 搜索与按需入库

- `GET /api/bangumi/search` 两种模式共用 envelope：`mode=episode` 分页返回单集资源（`page_size` 最大 30）；
  `mode=bangumi` 聚合上游前 2 页（最多 200 条单集）后按 `bangumiId` 去重，最多返回 24 部。
- 番剧模式 `truncated` 仍只在聚合后的番剧候选 >24 时置真并提示“结果较多，请补充关键词”；
  若上游单集在第 2 页后仍有 `has_more`，响应置 `upstream_more_unaggregated=true`（前端给非阻断提示），
  明确告知聚合不完整，避免静默丢失后续页可能出现的番剧。
- 未入库封面 `GET /api/bangumi/source-cover/{sourceId}` 免认证（`<img>` 无法带 Authorization）：
  `sourceId` 只接受 1..20 位纯数字，未知 `data_source` 返回 400；缓存命中优先（正缓存/负缓存都不
  创建 source），未命中才走进程级并发闸门 + 5s 短超时 + 404 负缓存，防止任意字符串刷上游。
- `POST /api/bangumi/ensure` 幂等入库：并发唯一约束冲突回滚后按 `keyword` 重查，仅当确实查到已有
  行才当作并发幂等返回；重查为空说明不是可归并冲突，记录日志并重新抛出（上层 500），不会误报 404。

### 蜜柑上游请求预算与缓存（只读审计结论）

| 路径 | 上游请求数（典型 / 上限） | 重复/并发控制 |
|---|---|---|
| 定时当前季/启动当前季日历刷新 | 每小时 1 次 `GET /bangumi` / 硬上限 20 页 | 与旧季批量、管理端共用 `calendar_refresh_lock`；自动任务排队等待，手动冲突 409；整季刷新不缓存 |
| 最近 4 个旧季度批量刷新 | 启动 1 次 + 每 24h 4 次 `GET /bangumi`（每季仍受 20 页上限） | 与当前季/手动共用 `calendar_refresh_lock`，逐季串行；成功才刷新该季 24h 覆盖，失败不记新鲜且后续退回详情检查 |
| 搜索 episode | 每页 1 次 `GET /search` | 60s 搜索页缓存（key 含 data_source/keyword/page/page_size）；同 key singleflight 合并；不同 key 进程级并发上限 8、上游超时 10s |
| 搜索 bangumi | 0~2 次 `GET /search`（每页 100 条，最多前 2 页 200 条）+ 最多 12 次未入库详情 `GET /bangumi/{id}` | 搜索页复用上项缓存/singleflight；本地已入库记录不再补取详情；详情补齐限 12 个 ID、4 并发、单项 5s / 整体 7s |
| 详情补齐 / source-cover / ensure 详情 | 缓存命中 0；未命中 1 次 `GET /bangumi/{id}` | 共享详情缓存：正缓存 300s、404 负缓存 60s；同 key singleflight 合并并发；详情上游进程级并发闸门 4 |
| source-cover 封面图片 | 详情缓存命中 0；封面原图/缩略图磁盘缓存命中 0 | 先查详情缓存再决定是否建 source；未入库封面才下载并落盘缓存，下载自身 20s 超时 |
| 剧集定时刷新 | 待同步每轮 ≤10 部 × 1..3 页（≤30 次）；活跃/当前季覆盖 24h 兜底 ≤9 部 × 1..3 页（≤27 次）；分级停更复查 ≤10 部 ×（1 次轻量详情 + 变更时 1..3 页，≤40 次）；长番回填独立 ≤2 部/2 页（≤2 次），合计最坏 ≤99 次 | 四类独立预算；覆盖季度跳过逐部详情（旧季由日级批量信号兜底，覆盖内空 updatedAt 不例行拉剧集），覆盖失败/过期退回分级复查；整轮严格串行（并发 1）且每部/每页 2s 节流 |
| 详情页/手动剧集刷新 | 首次无本地剧集同步 1 页；已有剧集后台 1..2 页（10 分钟节流）；手动刷新 1..3 页 | `GET /api/bangumi/{id}/episodes?max_page=` 限制 1..50（默认 3） |

搜索页缓存与详情缓存均为进程内短 TTL，不新增数据库表；不实现 429/5xx/超时重试退避。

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
- `start_date`/`source_updated_at` 在 JSON 响应中序列化为带 `Z` 的 UTC ISO 8601（如
  `2027-01-01T00:00:00Z`）；内部仍以 naive UTC 存储/比较，`is_unaired` 判定语义不变。
- 数据源解析时间后，使用 `app/core/utils.py` 中的工具函数转换：
  - `utc_now()` - 获取当前 UTC 时间
  - `beijing_to_utc(dt)` - 北京时间转 UTC
  - `parse_utc_datetime(value)` - 蜜柑 API 的无偏移 UTC 时间字符串 -> UTC（不做二次时区转换）
- 当前番剧季度（`current_anime_season` 与前端 Calendar）统一按北京时间 `Asia/Shanghai` 计算
- 前端使用 `dayjs.utc(time).local().format()` 转为用户本地时间显示
