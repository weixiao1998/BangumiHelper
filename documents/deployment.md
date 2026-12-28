# Docker 生产部署

## 环境准备

宿主机需安装 Docker、Docker Compose、Caddy。

## 构建与启动

```bash
cp .env.example .env
# 修改 .env：SECRET_KEY 等（仅引导配置；运行时配置在管理 UI「系统设置」改）
docker compose -f docker-compose.yml up -d --build
```

镜像采用多阶段构建 + BuildKit 缓存挂载（uv / pnpm 依赖缓存），依赖不变时重建只跑代码拷贝层，速度很快。镜像已命名标签（`bangumi-helper-backend:latest` / `bangumi-helper-frontend:latest`），无代码变更时可直接 `docker compose -f docker-compose.yml up -d` 复用已有镜像。

> 开发/测试请用同一 Compose 项目里的 `backend-dev` / `frontend-dev` 热重载容器（共用生产 MySQL、网络和 `.env`，不替换生产容器），见 [development.md](development.md#docker-开发测试模式)。

容器运行后：

- 宿主机 Caddy 监听公网 `80/443`，把域名反代到 `localhost:10080`。
- 生产 frontend 仅绑定宿主机回环 `127.0.0.1:10080` → 容器内 `80`（容器里的 Caddy 只做静态文件托管和 `/api/*` 反代到 `backend:8000`）。
- 生产 backend 的 `8000` 只在 `bangumi-network` 容器网络内可访问，不对宿主机发布。
- MySQL 的 `3306` 只在 `bangumi-network` 内可访问；宿主机仅有管理调试用的回环映射 `127.0.0.1:13306 → 3306`，不要把它暴露到公网。

## 宿主机 Caddy 反向代理

宿主机安装 Caddy，负责多域名和 HTTPS 证书自动申请：

```bash
apt-get install -y caddy

cat > /etc/caddy/Caddyfile << 'EOF'
example.com {
    reverse_proxy 127.0.0.1:10080
}
EOF

systemctl reload caddy
```

- 宿主机 Caddy 监听 `80/443`，自动申请 Let's Encrypt。
- 容器内的 Caddy 仅做静态文件托管和 `/api/*` 反代到 backend，通过宿主机回环端口 `127.0.0.1:10080` 对外提供服务。
- 如需使用子域名，替换为 `bgm.example.com` 等即可。
- 不要再把 Caddy 指向前端开发服务器的宿主机端口 `25173`。

## 修改 .env 后重启

```bash
# backend 将 .env 作为只读文件挂载在 /app/.env；修改后重启容器使其重新读取（不重建镜像）
docker compose -f docker-compose.yml restart backend

# 如改动了 Dockerfile 或依赖镜像，需要重建
docker compose -f docker-compose.yml up -d --build backend frontend
```
