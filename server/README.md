# CZSC HTTP 计算服务

为 `admin_system_arco` 后台股票缠论分析页面提供结构化计算接口。

## 接口

- `GET /health`：服务健康检查
- `POST /api/analyze`：传入标准日线 OHLCV（`dt`, `open`, `high`, `low`, `close`, `vol`, `amount`），按 `freq` (`1d` / `1w` / `1mo`) 返回：
  - K 线、SMA5 / SMA20、成交量、MACD (12/26/9)
  - 分型连线 (`fx_line`)、笔连线 (`bi_line`)、有效中枢 (`zs_list`)
  - 历史一买扫描 (`first_buys`)、二买/三买标记 (`buy_signals`) 与默认黄金分割波段 (`default_wave`)

## 本地开发运行

```bash
uv pip install fastapi uvicorn
uv run --no-sync uvicorn server.app:app --host 0.0.0.0 --port 18080 --reload
```

## Docker 构建与 NAS（Linux AMD64）部署

### 方式一：通过 GitHub Packages (GHCR) 拉取镜像（推荐）

仓库已配置 [`.github/workflows/docker-publish.yml`](../.github/workflows/docker-publish.yml)，推送代码或打 `v*` 标签（也可在 GitHub Actions 页面手动 `Run workflow`）后会自动发布镜像 `ghcr.io/cute-angelia/czsc-api`。

```bash
# 若仓库 Package 为私有，首次在 NAS 需先登录 GHCR（PAT 需勾选 read:packages）
echo "<GITHUB_PAT>" | docker login ghcr.io -u cute-angelia --password-stdin

# 拉取并启动（使用仓库根目录 docker-compose.yml）
docker compose pull
docker compose up -d
```

> 若从 `feat/standalone-build` 分支触发构建，对应标签为 `ghcr.io/cute-angelia/czsc-api:feat-standalone-build`；合并到 `master` 后会自动打上 `latest` 标签。

### 方式二：本机或交叉构建镜像

```bash
# 本机直接构建运行（与宿主机同架构）
docker compose up -d --build

# 在 Mac (Apple Silicon) 交叉构建 linux/amd64 镜像并导出到 NAS
docker buildx build --platform linux/amd64 -t ghcr.io/cute-angelia/czsc-api:latest --load .
docker save ghcr.io/cute-angelia/czsc-api:latest | gzip > czsc-api-amd64.tar.gz
# 上传到 NAS 后导入并启动：
# docker load < czsc-api-amd64.tar.gz
# docker run -d --name czsc-api --restart unless-stopped -p 18080:18080 ghcr.io/cute-angelia/czsc-api:latest
```
