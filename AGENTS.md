# AGENTS.md

AI agent 操作指南。修改代码前必须阅读。

## 项目

BangumiHelper — 全栈番剧追踪与下载管理应用。聚合蜜柑计划数据源，按订阅过滤规则生成 RSS feed 供用户下载器拉取。多用户 + JWT 认证，首个注册用户自动成为管理员。

## 技术栈

| 层 | 技术 |
|---|------|
| 后端 | Python 3.14, FastAPI, async SQLAlchemy + aiomysql + MySQL, Pydantic v2, Alembic, uv 包管理 |
| 前端 | Vue 3 + TypeScript, Pinia, Vue Router, Element Plus, Axios, pnpm |
| 部署 | Docker Compose (backend + Caddy 反代 frontend) |

## 快速命令

```bash
# 后端本地开发
cd backend && uv venv --python 3.14 && source .venv/bin/activate
uv sync --extra dev                  # 安装依赖（含开发依赖）
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 18000
uv run ruff check . --fix            # lint + 自动修复
uv run bash migrate.sh upgrade       # 升级数据库

# 前端本地开发
cd frontend
pnpm dev                          # :25173（读取 vite.config.ts）
pnpm build                        # vue-tsc + vite build
pnpm lint                         # eslint --fix

# Docker 生产（静态前端仅绑定宿主机回环 10080，由宿主机 Caddy 对外）
docker compose -f docker-compose.yml up -d --build          # 构建+启动（有代码/依赖变更时）
docker compose -f docker-compose.yml up -d                  # 复用已命名镜像启动（无变更时）
docker compose -f docker-compose.yml restart backend        # 改 .env 后重启

# Docker 开发/测试（与生产共存；共用 db/network/.env/backend-data，只新增 dev 容器 + 源码挂载 + 热重载）
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build backend-dev frontend-dev  # 首次/依赖变更
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d backend-dev frontend-dev          # 直接启动
# 前端：宿主机回环 25173 -> dev 容器 25173（Vite HMR）；后端：28000 -> dev 容器 28000（--reload）
# 测试共享真实生产数据库，可能修改生产数据；dev 后端 SCHEDULER_ENABLED=false。
# 只停测试：docker compose -f docker-compose.yml -f docker-compose.dev.yml stop frontend-dev backend-dev
# 不要用 down：会连生产一起停掉。
```

## 目录结构速查

```
backend/
├── pyproject.toml            # 项目配置 + 依赖
├── uv.lock                   # uv 锁文件
├── .venv/                    # 虚拟环境 (uv 管理)
└── app/
    ├── main.py               # FastAPI 入口, lifespan 建表
    ├── core/
    │   ├── config.py         # pydantic-settings 读 .env
    │   ├── database.py       # 异步 SQLAlchemy + aiomysql (连接池)
    │   ├── security.py       # JWT + bcrypt
    │   ├── scheduler.py      # APScheduler 定时任务
    │   ├── constants.py      # 常量
    │   ├── system_config.py # 运行时系统配置 (DB + 内存缓存)
    │   └── utils.py          # 工具函数 (时间处理等)
    ├── models/models.py      # 所有 SQLAlchemy 模型 (单文件)
    ├── schemas/schemas.py    # 所有 Pydantic schema (单文件)
    ├── api/endpoints/        # 路由: auth, user, bangumi, subscription, subscription_group, rss, health, settings, invite_codes
    └── services/
        ├── data_sources/     # 插件化数据源: base, mikan
        └── rss_feed.py       # RSS feed 构造 + 时间/条数窗口控制 + 多订阅合并去重

frontend/src/
├── api/index.ts             # Axios 实例, /api baseURL, token 拦截, 401→login
├── stores/user.ts           # Pinia (组合式), localStorage token
├── router/index.ts          # 认证守卫
├── types.ts                 # 订阅/订阅组/规则字段共享类型
├── utils/filter.ts          # 规则表单转换与条件判断（不包含匹配逻辑）
├── utils/season.ts          # 季度计算/可选季度/日历 URL 查询规范化（Asia/Shanghai，冬→春→夏→秋）
├── components/              # SubscriptionWorkspace, SubscriptionGroupDialog, SubscriptionSettingsDialog, FilterRuleForm
├── views/                   # Calendar, BangumiDetail, EpisodeDetail(免认证 RSS 落地页), Search, Subscriptions, Settings, Login, Register
├── layouts/MainLayout.vue
└── @ 别名 → src/
```

## 关键约定

- **API 前缀**: 所有后端路由 `/api` 下
- **全异步**: async SQLAlchemy + async 路由
- **配置**: 环境变量 / `.env` (pydantic-settings)
- **包管理**: 使用 uv 管理依赖，`uv.lock` 锁定版本，应该尽量选用维护活跃的依赖
- **Node / pnpm 版本**: 前端统一 **Node 26**（当前 LTS，`frontend/Dockerfile` 的 `node:26-alpine`、CI `node-version: "26"`、仓库根 `.nvmrc`、`engines.node>=26` 四处保持一致）。**Node 26 起发行版不再自带 corepack**，Dockerfile 里要先 `npm install -g corepack@0.35.0 && corepack enable`。pnpm 版本**只在 `frontend/package.json` 的 `packageManager` 声明**（当前 pnpm 12）：Dockerfile 靠 corepack 跟随，CI 用 `pnpm/action-setup` 的 `package_json_file` 读取。pnpm 12 起构建脚本审批从 `onlyBuiltDependencies` 改为 `allowBuilds`（写在 `pnpm-workspace.yaml`，否则 `pnpm install` 报 `ERR_PNPM_IGNORED_BUILDS`），且 lockfile 会多一段记录 pnpm 自身版本的 YAML 文档（`packageManagerDependencies`），属正常格式
- **依赖安全**: JWT 用 PyJWT（`import jwt`），**不要**换回已停更的 python-jose（无修复版本的 critical CVE）；`cryptography` 必须显式依赖——MySQL 8 用户是 `caching_sha2_password`，PyMySQL 靠它连库（此前是被 `python-jose[cryptography]` 捎带装的）。前端传递依赖的版本抬升写在 `pnpm-workspace.yaml` 的 `overrides`（pnpm 10 起不再读 package.json 的 `pnpm` 字段），Dockerfile 的依赖层必须 `COPY` 该文件
- **插件模式**: 数据源 → 继承抽象基类 → `__init__.py` 注册字典 → 工厂函数获取
- **数据源**: 蜜柑数据源走公开 API v1（基址为运行时配置 `mikan_url` + `/api/v1`），不抓 HTML；时间字段（`startDate`/`updatedAt`/`publishedAt`）是 **UTC 无时区偏移**，用 `parse_utc_datetime()` 直接按 UTC 解析，禁止再按北京时间二次转换；网络/超时/非 2xx 抛 `DataSourceError`，全局映射为 502。旧 `search_by_keyword` 固定 `page=1&pageSize=100`（列表语义），搜索页单集资源走 `search_episodes` 分页（见下条）；季度列表按 `hasMore` 翻页取全但有硬上限（20 页），剧集接口 `max_page` 查询参数 1..50（默认 3），数据源内部同样钳制防异常 hasMore/极大值造成无界上游请求；蜜柑另提供 `fetch_episode_page(page, page_size)` 返回单页 `EpisodePage(items/total/has_more)`，供历史回填游标与第 3 页 has_more 判定复用单页请求，旧 `fetch_episode_of_bangumi` 兼容行为不变
- **搜索双模式**: `GET /api/bangumi/search?keyword=&mode=bangumi|episode`（`mode` 默认 `episode` 只保证旧调用不传 mode 时的默认模式语义；响应统一为新版 envelope，不再兼容旧裸数组 `SearchResult`，前端每次显式传 mode）；单集模式按 `page/page_size(默认24,≤30)/has_more` 返回真实 `bangumiId/bangumiTitle/subtitleGroupName/size/publishedAt/magnetUrl/torrentUrl`，前端按稳定 `id/hash` 追加去重；番剧模式先按 `bangumiId` 聚合上游单集资源（最多前 2 页 200 条，搜索页 60s 缓存 + 同 key singleflight）再合并本地标题/bangumiId 记录（统一按 `bangumiId` 去重，最多 24 部；仅候选超过 24 部才置 `truncated` 并提示“结果较多，请补充关键词”，上游单集还有更多页但候选未超不算截断；上游还有未聚合页时置 `upstream_more_unaggregated=true` 显式提示完整性，不静默丢失），未入库详情补齐限数量(12)+并发(4)+单项/整体短超时(5s/7s)+共享详情缓存(正 300s/404 负 60s + 同 ID singleflight)，上游失败有本地结果时降级并给 `warning`，全失败才 502；本地已入库记录不补取详情；搜索单集页缓存 60s、同 key singleflight、不同 key 上游并发闸门 8 + 10s 超时；未入库卡封面统一走免认证 `GET /api/bangumi/source-cover/{sourceId}?data_source=&w=` 代理/缩略图（复用 cover_cache 域名别名兜底，已入库卡仍走 `/api/bangumi/{id}/cover`；sourceId 仅允许 1..20 位纯数字，未知 data_source 返回 400，缓存命中优先不建 source，未命中受进程级并发闸门(4)+5s 超时+负缓存限制并与搜索/ensure 共享详情缓存，免认证是因 `<img>` 无法带 JWT）。搜索本身不写库；点击未入库结果/快捷订阅调用 `POST /api/bangumi/ensure`（幂等详情入库，已有记录直接返回；复用共享详情缓存与同 ID singleflight 合并并发上游请求；并发唯一约束冲突回滚后仅当按 keyword 确实重查到已有记录才返回，重查为空记录日志并 re-raise 让上层 500）后再进 `/bangumi/:id` 或订阅弹窗。搜索页 `keyword/mode/page` 写入 URL 查询参数，单集模式发布时间统一北京时间展示
- **手动季度刷新**: 管理员可在「设置 → 数据管理」或日历页选年份/季度刷新；后端入口为管理员专用 `POST /api/bangumi/refresh?year=&season=`（季节仅 春/夏/秋/冬，年份按 `AnimeSeason` 校验；`year`/`season` 需成对提供，都不传时保留全量刷新兼容），复用 `fetch_and_save_bangumi` 的全量 seasons 幂等 upsert 与 `DataSourceError→502`，返回 `count`；与定时日历刷新共用进程内 `calendar_refresh_lock`，冲突返回 409。刷新期间前端禁用重复提交并展示加载/成功数量/失败可重试状态
- **自动季度刷新**: 当前季（Asia/Shanghai）保持 `CALENDAR_REFRESH_INTERVAL`（默认每小时）刷新；启动时及此后每 24h 批量刷新最近 4 个旧季度（按实际播出顺序 冬→春→夏→秋 倒推，例如 2027 冬的旧季为 2026 秋、2026 夏、2026 春、2026 冬），每个旧季单独复用 `fetch_and_save_bangumi`/分页/upsert，不删除旧 seasons，不新增外部 API。自动刷新遇到 `calendar_refresh_lock` 被占用时排队等待（不整轮跳过），管理员手动刷新仍保持锁占用即 409；每个 `(data_source, year, season)` 只在真实成功时记录进程内刷新时间与本次返回 keyword 覆盖范围（24h TTL），失败不更新成功时间且立即使旧覆盖失效；重启/无覆盖记录时保守退回逐部详情检查，因此不新增 DB 字段或 migration 017。旧季刷新产生的 `updatedAt` 变化走与当前季/手动刷新相同的持久化 pending 标记
- **剧集定时刷新**: 日历刷新（定时当前季/最近 4 旧季/管理员手动指定季）直接比较本次 API `updatedAt` 与旧 `source_updated_at`：新番、首次非空、变为新时间写持久化 `episode_sync_pending_at`（清空 updatedAt 则撤销，不变不重标），不额外请求详情；`updatedAt` 解析/写入/比较统一用 `normalize_utc_second()` 截断到整秒（兼容 MySQL `DATETIME(0)`，避免微秒每小时重复标 pending 或停更误判）。`core/scheduler.py` 发现阶段只复制普通候选值，随后每部番剧用独立 AsyncSession 按 ID 重新加载，任一失败 rollback 只 expire 自己且不阻断后续 pending/active/停更/回填队列；每轮优先待同步（按最新变化倒序、≤10 部，直接拉前 3 页），成功用条件 UPDATE（`WHERE episode_sync_pending_at = 读取旧值`）清标记，`rowcount=0` 保留并发写入的新标记并仍提交剧集 upsert，失败回滚保留标记。被最近一次成功季度刷新覆盖且有 `updatedAt` 信号的番剧跳过逐部详情复查，以批量刷新 + pending 为主：当前季覆盖保留现有 24h 全量兜底，最近 4 旧季覆盖由日级批量刷新本身兜底、不再逐部拉取；覆盖季度内始终 `updatedAt` 为空的番剧不例行拉 3 页，等批量刷新出现非空信号写 pending 后再处理。未覆盖（刷新失败/过期/更早历史季）的活跃番保留 1h–12h 自适应 CD（每轮 ≤9 部）；最近一集 >15 天的停更番按最新剧集时间分级复查详情信号（>15≤30 天 24h、>30≤90 天 3 天、>90≤365 天 7 天、>365 天 30 天；超过阈值才升级，最久未检查优先，每轮 ≤10 部，仅无本地剧集/上游 updatedAt 变化/日历推进时才拉 3 页）。第 3 页仍 `has_more` 且本地历史明显不完整（首次无剧集或已知 total 大于本地覆盖）时建持久化回填游标 `episode_backfill_next_page`（4..50），独立低优先级预算每轮 ≤2 部/2 页、严格串行 2s、按标题幂等且不覆盖既有链接/id；到第 50 页或 `has_more=false` 停止，total >5000 写 `episode_backfill_capped_total` 并告警。整轮并发 1、每部/页 2s 节流，单轮最坏请求 ≤10*3+9*3+10*4+2=99（旧策略 100）；不做 429/5xx/超时退避；获取的 source 统一在 finally 关闭（单个关闭失败不阻断其余 source/锁释放）
- **下载投放方式**: 只有 RSS（服务端出 feed，用户下载器拉取）。目标形态是公网共享实例，用户下载器在各自 NAT 后，服务器**无法**主动推送，因此不提供"服务器直推下载器"的字段与接口；下载器地址/凭据不应再进入数据模型
- **订阅组**: 用户可创建多个 `subscription_groups`；每个组有一份组默认过滤规则、启用状态、组级 RSS token。每个用户至少保留一个组（注册自动创建「默认订阅组」，最后一个组不可删除）。删除有订阅的组必须显式 `delete_subscriptions=true`，前端二次确认后级联删除订阅
- **订阅归属**: `subscriptions.group_id` 非空；同一番剧可订阅到多个组，但同一组内不允许重复。移动订阅到其他组时目标组内不能已有同一番剧
- **过滤规则来源**: 订阅在任一时刻只有一份生效规则，由 `subscriptions.filter_mode` 决定（`inherit`=整份组默认规则 / `custom`=整份订阅自身规则），**互斥不叠加、不做字段级混搭**；**空规则（无条件）= 不过滤**；判定只在后端 `core/filter_utils.py` 实现一处，前端不得再复制一份（详情页用 `GET /subscriptions/{id}/filtering` 拿命中集）
- **订阅工作区**: 「我的订阅」展开面板为内联工作区（<768px 改为全屏面板），复用 `SubscriptionWorkspace`。剧集列表走只读本地接口 `GET /api/subscriptions/{id}/episodes`（`scope=matched|all`、`subtitle_group` 名称/番剧字幕组 id、`page/page_size≤50`，后端复用 `filter_utils` 判定并返回 `matches_rules` 与字幕组分面）；该 GET 绝不访问蜜柑/触发上游抓取，本地无剧集时的「刷新剧集」仍走现有 `POST /api/bangumi/{id}/refresh-episodes`。首屏 10 条、加载更多每次 +10 去重、面板上限 50 条（超出跳番剧详情）；切 tab/字幕组只局部刷新右表，规则保存后静默重拉，不关闭面板
- **组暂停**: `subscription_groups.status=0` 时整组暂停：组 feed 返回 404、用户级全部 feed 跳过；不修改组内订阅的 `status`
- **RSS 类型**: 只有两类——组 feed `GET /api/rss/group/{id}?token=`（主入口）与用户级全部 feed `GET /api/rss/user/{id}?token=`；**没有**单订阅 feed、没有 `/downloaders/rss` 旧路径。token 只有用户级 + 组级两种
- **RSS 条目语义**（对齐蜜柑 feed）: 条目 `<link>` 指向站内落地页 `/episode/{id}`（前端 `EpisodeDetail.vue`，数据由免认证的 `GET /api/bangumi/episodes/{id}` 提供），种子只放 `<enclosure>`；**不要**把种子/磁力写进 `<link>`，否则在阅读器里点标题会直接下载 .torrent。仅当该集没有种子文件、只有磁力时才让 `<link>` 退回 magnet（enclosure 无法承载磁力）。频道 `<image>` 指向 `{base}/feed-icon.png`（144×144，`frontend/public/`），阅读器只认它显示订阅源头像——站点的 favicon 不会被自动采用
- **单文件模型**: `models/models.py`; 所有 Pydantic schema 在 `schemas/schemas.py`
- **前端自动导入**: Element Plus 组件/图标无需手动 import
- **Lint**: Ruff line-length=120, target=py314, 忽略 E501
- **认证**: JWT, 首个注册用户自动成为管理员
- **季度建模**: 番剧与季度（年份+春/夏/秋/冬）是多对多（半年番/年番跨多季），用 `bangumi_seasons` 关联表表达，不放 bangumi 列；季度值与蜜柑 `season` 参数一致。刷新时把 API 返回的完整 `seasons` 去重后批量幂等 upsert（先按 `(bangumi_id, year, season)` 预查，避免 N+1），**不删除旧关联**；`type=WEB` 入库并以 `update_time=WEB` 单独分组，剧场版/OVA 分别为 `Movie`/`OVA`
- **灰卡/未开播状态**: `bangumi.start_date`、`source_updated_at`、`is_gray`（migration 015，全部可空以兼容旧数据）；`is_gray=True` 表示蜜柑 `updatedAt` 为空（暂无资源），`is_unaired` 按 `start_date > now` 实时计算并在 API 输出。上游清空 `startDate`/`updatedAt` 时本地 `start_date`/`source_updated_at` 一并写回 None（避免 `is_unaired` 永久残留）；`start_date`/`source_updated_at` 在 JSON 响应中以带 `Z` 的 UTC ISO 8601 输出（不改变内部判定语义）。`Bangumi.status` 是历史未使用字段，不要复用。前端日历/详情按 `is_unaired` 显示“未开播”、按 `is_gray && !is_unaired` 显示“已开播 · 暂无资源”，日历卡片对两者加 `.bangumi-card--gray`；Movie/OVA/WEB 在日历卡片与详情页显示类型角标；卡片/详情 seasons 默认折叠为最近 2 季，其余用 `+N` 展开/收起（完整 seasons 仍入库保留）
- **配置分层**: 引导配置（SECRET_KEY/DB_* 等）在 `.env`，改后需 `up -d` 重建容器；运行时配置（MIKAN_URL/代理/注册模式 等）存 DB，由管理 UI「系统设置」维护，即时生效；已弃用的 `mikan_username`/`mikan_password` 不再读写（旧 DB 行保留但不读取/不暴露）
- **时间处理**: 后端统一使用 UTC 时间存储和传输，前端使用 `dayjs.utc().local()` 转为用户本地时间显示。时间工具函数位于 `app/core/utils.py`；当前番剧季度前后端统一按 `Asia/Shanghai` 判定（避免 UTC 月初 8 小时错位）
- **日历季度选择与详情返回**: 前端统一用 `utils/season.ts` 按 Asia/Shanghai 与 冬→春→夏→秋 计算；日历与设置手动刷新只展示已到来季度（历史年四季，当前年截至当前季，无未来年/季），日历 `year/season` 与非当前季同步到 URL query（当前季不带参数，非法/未来参数以 `replace` 回退当前季）；从日历进入详情携带该 query，详情返回优先浏览器历史回退，无站内历史时回日历并沿用合法 query（不要把全局返回硬编码为日历）
- **日历季度选择器与分组快速导航**: 日历季度选择使用可复用 `components/SeasonPicker.vue`（年份倒序分组、同年秋→夏→春→冬最近在前、仅展示已到来季度，状态仍以 URL query 为唯一来源、一次选择只发一次日历请求）；页头与分组之间按 `sortFromToday` 实际非空分组动态生成 `星期X · N` 快捷导航，在 `.main-content` 滚动容器内吸顶（sticky、滚动测量、scroll listener root 与点击滚动均以 `.main-content` 为准，不是 window），移动端不隐藏并支持单行横向滚动 chips、当前 chip 居中与 reduced-motion
- **封面代理**: `GET /api/bangumi/{id}/cover` 免认证（`<img>` 无法携带 JWT header）；支持 `?w=`（64~1600）返回缩略图并缓存到 `{DATA_DIR}/covers`。列表/卡片用 `utils/cover.ts` 的 `coverThumb`/`coverSrcset` 按显示宽度取小图（避免浏览器把 1200px 原图大幅缩小导致线条发黑），详情页保持原图

## 详细文档索引

| 主题 | 路径 |
|------|------|
| 开发指南（新增数据源、RSS feed/窗口语义、时间处理规范、Docker 开发模式） | [documents/development.md](documents/development.md) |
| 订阅组设计（组规则、组 feed、迁移 014、我的订阅页交互） | [documents/subscription-groups.md](documents/subscription-groups.md) |
| 订阅/自动下载重构设计（为何只用 RSS、窗口语义、决策记录） | [documents/auto-download-redesign.md](documents/auto-download-redesign.md) |
| 过滤规则历史设计（全局默认规则 vs 订阅自定义；014 起已改为组规则） | [documents/filter-redesign.md](documents/filter-redesign.md) |
| Docker 生产部署、Caddy 配置、数据源刷新 | [documents/deployment.md](documents/deployment.md) |
| 运维操作（容器内 mysql 操作数据库、迁移 014 前置清理等） | [documents/operations.md](documents/operations.md) |

## AGENTS.md 维护

完成任务后，如涉及以下情况，应及时更新本文件：
- 新增关键约定或设计决策
- 修改目录结构
- 新增常用命令
- 变更技术栈或架构
- 发现需要让 AI agent 注意的事项

**原则**：本文件应保持高效简洁，便于 AI agent 快速理解项目结构和约定，避免冗余描述。
