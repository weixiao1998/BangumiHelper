# BangumiHelper - 追番助手

一个现代化的追番助手网站，支持多数据源、多用户、过滤规则与 RSS 自动下载。

## ✨ 功能特性

- 📺 **番剧日历** - 按星期展示当季番剧列表，可选年份+季度浏览
- 🛠️ **管理员季度刷新** - 在「设置 → 数据管理」或日历页按年份+季度手动刷新番剧列表并查看入库数量
- 🔍 **多数据源（插件化）** - 当前内置蜜柑计划数据源
- 🗂️ **分组订阅** - 按年份/主题创建多个订阅组，每组独立规则、独立暂停、独立 RSS
- 🔔 **RSS 自动下载** - 服务端生成过滤后的组 feed，交给你的下载器拉取（无需暴露下载器）
- 🔗 **多种下载方式** - 磁力链接、种子文件、RSS 订阅
- 👥 **多用户系统** - 用户注册登录，数据隔离
- 🎯 **智能过滤** - 组默认规则 + 订阅自定义规则二选一，支持关键词、字幕组、语言、集数范围、正则

## 🛠 技术栈

| 组件 | 技术 |
|------|------|
| 后端 | FastAPI + Python 3.14 + SQLAlchemy + MySQL (aiomysql) + uv |
| 前端 | Vue 3 + Vite + Element Plus + TypeScript |
| 部署 | Docker + Docker Compose |

## 🚀 快速开始

### Docker 开发/测试（推荐，热重载）

开发/测试与生产共用 MySQL、Docker 网络、backend-data 卷和 `.env`，但在同一个 Compose 项目里运行独立的 `frontend-dev` / `backend-dev` 容器；不需要独立数据库或网络，也不会替换生产容器。

```bash
# 1. 克隆项目并进入目录
git clone <repository-url>
cd BangumiHelper

# 2. 准备生产环境变量（开发栈复用其中的数据库连接和 SECRET_KEY；首次部署前设置 SECRET_KEY）
cp .env.example .env

# 3. 启动生产（宿主机 Caddy 反代 127.0.0.1:10080）
docker compose -f docker-compose.yml up -d --build

# 4. 首次或依赖变更：在已有生产项目旁构建并启动测试服务
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build frontend-dev backend-dev

# 5. 以后启动测试服务（改源码自动热重载，无需重建镜像）
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d frontend-dev backend-dev
```

- 测试前端（Vite HMR）：宿主机和测试容器内统一使用端口 `25173`，宿主机仅监听 `127.0.0.1:25173`。在远程服务器上先建立 SSH 隧道 `ssh -L 25173:127.0.0.1:25173 hk99_debian`，再打开 `http://localhost:25173`。
- 测试后端（uvicorn `--reload`）：宿主机和测试容器内统一使用端口 `28000`，宿主机仅监听 `127.0.0.1:28000`；可经隧道打开 `http://localhost:28000/docs` 调试，前端开发页面通过 `backend-dev:28000` 容器网络代理。
- 测试共享**真实生产库和 backend-data 卷**，测试操作会直接改生产数据，请避免破坏性操作；测试后端设置了 `SCHEDULER_ENABLED=false`，不会重复执行生产后端的定时抓取任务。
- 只停止测试服务：`docker compose -f docker-compose.yml -f docker-compose.dev.yml stop frontend-dev backend-dev`。不要用 `down`，它会停掉整个项目，包括生产。依赖变化时才需要重建，见 [开发文档](documents/development.md#docker-开发测试模式)。

> 生产部署：`docker compose -f docker-compose.yml up -d --build`。生产前端只绑定宿主机回环 `127.0.0.1:10080`（容器内端口 `80`），由宿主机 Caddy 对外提供 HTTPS，详见 [部署文档](documents/deployment.md)。

### 本地开发（无 Docker）

适用于 IDE 断点调试等场景，需自行安装 Python 3.14 / Node / pnpm，命令见 [开发指南](documents/development.md#本地开发无-docker)。

## ⚙️ 配置说明

### 引导配置（.env 文件）

改后需 `docker compose up -d` 重建容器生效：

| 变量名 | 说明 | 默认值 |
|--------|------|--------|
| `SECRET_KEY` | JWT密钥（必须修改） | - |
| `DB_TYPE` | 数据库类型（mysql / postgresql） | `mysql` |
| `DB_HOST` / `DB_USER` / `DB_PASSWORD` | 数据库主机 / 账号 / 密码 | `db` / `bangumi` / `bangumi` |
| `DB_NAME` | 数据库名 | `bangumi` |
| `CALENDAR_REFRESH_INTERVAL` | 番剧日历刷新间隔（小时） | `1` |

### 运行时配置（管理 UI）

蜜柑URL、蜜柑账号密码、代理地址、注册模式等运行时配置，登录管理员账号后在「设置 → 系统配置」页面修改，保存后即时生效，无需重启容器。

## 📖 使用指南

### 首次使用

1. 访问网站，点击注册
2. 第一个注册的用户自动成为管理员
3. 管理员在「设置 → 数据管理」选择年份和季度刷新对应季度的番剧列表（或到日历页切换年份/季度后点「刷新列表」）

> 番剧剧集由后台定时刷新：活跃番剧按自适应间隔更新；超过 15 天没有新集的停更番不会被永久跳过，
> 而是低频检查蜜柑详情接口的更新时间信号，只有上游确有变化时才重新拉取剧集。

### 订阅番剧

1. 在「我的订阅」页先创建一个订阅组（如「2025 追番」），可在「组设置」里配置组默认过滤规则
2. 在首页番剧日历中找到想追的番剧，点击番剧卡片进入详情页
3. 点击「订阅」并选择订阅组；同一部番剧可以订阅到多个组，但同一组内只能有一条订阅

### 开启自动下载（RSS）

服务端只负责**生成 feed**，由你自己的下载器定时拉取——因此下载器在 NAT 之后也能工作，
不需要把它暴露到公网。

1. 在「我的订阅」页选中订阅组，点「组 RSS」，复制该组的订阅链接（或一键重新生成）
2. 在 qBittorrent / Transmission 中添加 RSS 订阅，粘贴该链接
3. 保存路径、分类、做种规则等在**下载器的 RSS 规则里**设置；不同组可以各自使用不同的分类/路径
4. 过滤（关键词 / 字幕组 / 语言 / 集数 / 正则）已由服务端完成，客户端不必再配关键词

> feed 默认只输出最近 **60 天**或最近 **100 条**（取先到者），避免首次添加时把历史全集灌进下载器。
> 可用 `?days=` / `?limit=` 覆盖，`0` 表示不限。
>
> 暂停订阅组会返回 404；暂停组与暂停订阅都不会进入 feed。设置页还保留一个用户级「全部订阅」
> 聚合 RSS，聚合所有启用组/订阅并按集去重。

### 下载单集

1. 进入番剧详情页，选择字幕组
2. 「复制磁力」交给本机下载器，或「下载种子」获取 `.torrent` 文件

## 📁 项目结构

```
BangumiHelper/
├── backend/                 # 后端代码
│   ├── app/
│   │   ├── api/            # API 路由
│   │   ├── core/           # 核心配置
│   │   ├── models/         # 数据模型
│   │   ├── schemas/        # 数据模式
│   │   ├── services/       # 业务逻辑
│   │   │   ├── data_sources/  # 数据源爬虫
│   │   │   └── rss_feed.py    # RSS feed 构造与窗口控制
│   │   └── main.py         # 应用入口
│   ├── Dockerfile
│   ├── .dockerignore
│   └── pyproject.toml
├── frontend/               # 前端代码
│   ├── src/
│   │   ├── api/           # API 请求
│   │   ├── router/        # 路由配置
│   │   ├── stores/        # 状态管理
│   │   └── views/         # 页面组件
│   ├── Dockerfile
│   └── package.json
├── docker-compose.yml      # Docker 编排（生产）
├── docker-compose.dev.yml  # Docker 附加编排（开发/测试容器，热重载，共用同一网络和数据库）
├── .env.example            # 环境变量示例
└── README.md
```

## 🔧 开发命令

```bash
# 后端
cd backend
uv sync --extra dev         # 安装依赖（含开发依赖）
uv run pytest               # 运行测试
uv run ruff check . --fix   # 代码检查 + 自动修复
uv run mypy .               # 类型检查

# 前端
cd frontend
pnpm dev                    # 开发服务器
pnpm build                  # 构建
pnpm lint                   # 代码检查
```

## 📄 License

MIT License
