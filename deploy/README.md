# Finance Advance — Deployment Guide

## 架构

```
deploy/
  docker/
    Dockerfile.feishu-bot     # 飞书 Bot FastAPI 服务 (port 8080)
    Dockerfile.web-server      # Web 聊天 UI + API (port 8001)
    Dockerfile.a-share-mcp     # A股 MCP 数据服务 (port 7999)
    Dockerfile.feishu-web      # 飞书内嵌前端 (port 8000, 可选)
    .dockerignore
  k8s/
    namespace.yaml
    configmap.yaml
    secret.template.yaml
    feishu-bot/                # Deployment + Service
    web-server/
    a-share-mcp/
    ingress.yaml
```

## 快速开始

### 1. 构建镜像

```bash
# 构建所有镜像
docker build -f deploy/docker/Dockerfile.feishu-bot -t feishu-bot:local .
docker build -f deploy/docker/Dockerfile.web-server -t web-server:local .
docker build -f deploy/docker/Dockerfile.a-share-mcp -t a-share-mcp:local .
# 可选
docker build -f deploy/docker/Dockerfile.feishu-web -t feishu-web:local .
```

### 2. 配置密钥

```bash
# 编辑 secret.template.yaml 或直接创建 Secret
kubectl create namespace finance-advance

kubectl -n finance-advance create secret generic finance-advance-secret \
  --from-literal=OPENAI_COMPATIBLE_API_KEY=<your-api-key> \
  --from-literal=FEISHU_APP_ID=<your-app-id> \
  --from-literal=FEISHU_APP_SECRET=<your-app-secret> \
  --from-literal=FEISHU_BITABLE_APP_TOKEN=<your-bitable-token> \
  --from-literal=FEISHU_BOT_DEFAULT_CHAT_ID=<chat-id>
```

### 3. 修改 ConfigMap

编辑 `deploy/k8s/configmap.yaml`，替换：
- `<your-llm-base-url>` — LLM API 地址
- `<your-model-name>` — 模型名称

### 4. 修改 Ingress

编辑 `deploy/k8s/ingress.yaml`，将 `finance-advance.example.com` 替换为实际域名。

### 5. 部署

```bash
kubectl apply -f deploy/k8s/namespace.yaml
kubectl apply -f deploy/k8s/configmap.yaml
kubectl apply -f deploy/k8s/
```

### 6. 验证

```bash
# 检查 Pod 状态
kubectl -n finance-advance get pods

# 健康检查
curl http://<ingress-ip>/health
curl http://<ingress-ip>/api/health
```

## CI/CD

Push 到 `main` 分支会自动触发 `.github/workflows/docker-build.yml`，构建并推送镜像到 GitHub Container Registry (`ghcr.io`)。

## 环境变量说明

| 变量 | 用途 | 敏感 |
|---|---|---|
| `OPENAI_COMPATIBLE_API_KEY` | LLM API 密钥 | ✅ Secret |
| `OPENAI_COMPATIBLE_BASE_URL` | LLM API 地址 | ❌ ConfigMap |
| `OPENAI_COMPATIBLE_MODEL` | 模型名称 | ❌ ConfigMap |
| `FEISHU_APP_ID` | 飞书应用 ID | ✅ Secret |
| `FEISHU_APP_SECRET` | 飞书应用密钥 | ✅ Secret |
| `FEISHU_BITABLE_APP_TOKEN` | Bitable Token | ✅ Secret |
| `MCP_SERVER_URL` | MCP 服务地址 | ❌ ConfigMap |
| `AGENT_EXECUTION_MODE` | Agent 执行模式 | ❌ ConfigMap |

## 注意事项

1. **飞书 Webhook 需要 HTTPS**：配置 Ingress TLS 或使用 Cloudflare Tunnel
2. **Baostock 登录共享**：MCP Server 单副本运行（全局 Session 共享），扩展前需改造
3. **BackgroundTasks**：feishu-bot 使用 FastAPI 内置 BackgroundTasks，Pod 重启会丢失未完成的任务
4. **LoRA Scorer**：默认关闭（`USE_LOCAL_LORA_SCORER=false`），如需启用需挂载模型文件 PVC
