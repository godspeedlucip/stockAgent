# Finance Advance 部署配置文档

> 适用环境：Ubuntu 20.04 / 22.04 / 24.04  
> 部署方式：Docker + Kubernetes（k3s 轻量发行版）

---

## 目录

- [1. 前置环境](#1-前置环境)
- [2. 项目结构](#2-项目结构)
- [3. 配置清单](#3-配置清单)
- [4. 构建镜像](#4-构建镜像)
- [5. 部署到 K8s](#5-部署到-k8s)
- [6. 验证部署](#6-验证部署)
- [7. 飞书 Webhook 公网暴露](#7-飞书-webhook-公网暴露)
- [8. 常用运维命令](#8-常用运维命令)
- [9. 故障排查](#9-故障排查)

---

## 1. 前置环境

### 1.1 安装 Docker

```bash
# 卸载旧版本（如有）
sudo apt-get remove docker docker-engine docker.io containerd runc

# 安装依赖
sudo apt-get update
sudo apt-get install -y \
    ca-certificates \
    curl \
    gnupg \
    lsb-release

# 添加 Docker 官方 GPG 密钥
sudo mkdir -p /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | \
    sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg

# 添加 APT 源
echo \
  "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
  https://download.docker.com/linux/ubuntu $(lsb_release -cs) stable" | \
  sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

# 安装 Docker Engine
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

# 将当前用户加入 docker 组（免 sudo）
sudo usermod -aG docker $USER
newgrp docker

# 验证
docker version
docker run hello-world
```

### 1.2 安装 k3s（轻量 Kubernetes）

k3s 是 Rancher 出品的轻量 K8s，单机部署推荐首选：

```bash
# 安装 k3s（一行命令）
curl -sfL https://get.k3s.io | sh -

# 将 kubeconfig 拷贝到用户目录
mkdir -p ~/.kube
sudo cp /etc/rancher/k3s/k3s.yaml ~/.kube/config
sudo chown $USER:$USER ~/.kube/config

# 验证集群状态
kubectl get nodes
kubectl get pods -A
```

> 备选方案：minikube  
> `curl -LO https://storage.googleapis.com/minikube/releases/latest/minikube-linux-amd64 && sudo install minikube-linux-amd64 /usr/local/bin/minikube && minikube start --driver=docker`

### 1.3 安装 kubectl（如果使用 minikube 或独立 K8s）

k3s 自带 `kubectl`，无需额外安装。如需要独立安装：

```bash
curl -LO "https://dl.k8s.io/release/$(curl -L -s https://dl.k8s.io/release/stable.txt)/bin/linux/amd64/kubectl"
sudo install -o root -g root -m 0755 kubectl /usr/local/bin/kubectl
```

---

## 2. 项目结构

```
finance_advance/
├── app/                          # 飞书 Bot FastAPI 应用
│   ├── feishu_app.py             #   入口（port 8080）
│   ├── config.py                 #   配置加载
│   ├── integrations/             #   飞书 API 集成
│   ├── services/                 #   任务编排
│   └── strategy/                 #   投资策略引擎
├── frontend/                     # Web 聊天前端
│   └── server.py                 #   FastAPI 入口（port 8001）
├── Financial-MCP-Agent/          # 多智能体分析引擎
│   └── src/
│       ├── main.py               #   CLI 入口 / 被导入
│       └── tools/
│           └── mcp_config.py     #   MCP 连接配置
├── a-share-mcp-is-just-i-need/   # A股 MCP 数据服务
│   └── mcp_server.py             #   入口（port 7999, SSE模式）
├── feishu/                       # 飞书内嵌前端（可选）
│   ├── web/                      #   React + Vite
│   └── backend_api/              #   FastAPI stub
├── deploy/
│   ├── docker/                   # Dockerfiles
│   ├── k8s/                      # Kubernetes 清单
│   └── CONFIG.md                 # 本文档
├── requirements.txt              # Python 主依赖
├── requirements-mcp.txt          # MCP 服务最简依赖（新增）
└── .github/workflows/            # CI/CD
```

### 运行时服务与端口

```
                    ┌─────────────────────────────────────┐
                    │           K8s Cluster                │
                    │                                      │
 [飞书平台]          │  ┌───────────┐    ┌──────────────┐  │
    │               │  │feishu-bot │───▶│  a-share-mcp │  │
    │  webhook      │  │  :8080    │    │    :7999     │  │
    ▼               │  └─────┬─────┘    └──────┬───────┘  │
 [Ingress] ─────────┤        │                 │          │
    │               │        │         Baostock API        │
    │  HTTP         │        │         (免费, 无需密钥)      │
    ▼               │  ┌─────▼─────┐                      │
 [浏览器]           │  │web-server │                      │
                    │  │  :8001    │                      │
                    │  └───────────┘                      │
                    └─────────────────────────────────────┘
```

---

## 3. 配置清单

部署前需要完成以下配置，请逐项核对。

### 3.1 必需的外部服务

| 服务 | 用途 | 获取方式 |
|------|------|----------|
| OpenAI 兼容 API | 大模型推理（所有分析的核心） | 阿里百炼 / DeepSeek / OpenAI / 自建 vLLM |
| 飞书开放平台应用 | Bot 消息收发 + Bitable 数据库 | [飞书开发者后台](https://open.feishu.cn) |
| Baostock | 免费 A 股数据源 | 无需注册，代码内自动连接 |

### 3.2 必需的环境变量

#### 密钥类（放入 K8s Secret）

| 变量名 | 示例值 | 说明 |
|--------|--------|------|
| `OPENAI_COMPATIBLE_API_KEY` | `sk-xxxxxxxx` | LLM API 密钥 |
| `FEISHU_APP_ID` | `cli_xxxxxxxxxxxx` | 飞书应用 App ID |
| `FEISHU_APP_SECRET` | `xxxxxxxx` | 飞书应用 App Secret |
| `FEISHU_BITABLE_APP_TOKEN` | `xxxxxxxx` | Bitable 多维表格 token |
| `FEISHU_BOT_DEFAULT_CHAT_ID` | `oc_xxxxxxxx` | 默认群聊 ID（可选） |
| `FEISHU_EVENT_VERIFY_TOKEN` | `xxxxxxxx` | 事件验证 token（可选） |
| `FEISHU_EVENT_ENCRYPT_KEY` | `xxxxxxxx` | 事件加密 key（可选） |

#### 配置类（已在 ConfigMap 中预填，按需修改）

| 变量名 | 默认值 | 说明 |
|--------|--------|------|
| `OPENAI_COMPATIBLE_BASE_URL` | `<需填写>` | LLM API 地址，如 `https://dashscope.aliyuncs.com/compatible-mode/v1` |
| `OPENAI_COMPATIBLE_MODEL` | `<需填写>` | 模型名，如 `qwen-plus` / `deepseek-chat` |
| `AGENT_EXECUTION_MODE` | `baostock_parallel3` | Agent 执行模式 |
| `MCP_SERVER_URL` | `http://a-share-mcp:7999/sse` | MCP 服务内网地址（部署无需修改） |
| `DEFAULT_ANALYSIS_MODE` | `hybrid` | 默认分析模式 |

### 3.3 飞书应用配置步骤

1. 登录 [飞书开发者后台](https://open.feishu.cn)
2. 创建企业自建应用 → 获取 **App ID** 和 **App Secret**
3. 开启能力：
   - **机器人**：启用并配置消息接收
   - **事件订阅**：订阅 `im.message.receive_v1` 事件，回调 URL 填你的域名 `/feishu/events`
4. 创建多维表格（Bitable），记录表格 ID 作为 `FEISHU_BITABLE_APP_TOKEN`
5. 在 Bitable 中创建以下表格（表名可自定义）：
   - 用户画像表（字段：`user_id`, `open_id`, `nickname`, `risk_tolerance`）
   - 账户快照表
   - 持仓表
   - 分析任务表
   - 策略建议表

### 3.4 编辑配置文件

#### Step 1 — ConfigMap

编辑 `deploy/k8s/configmap.yaml`，替换以下占位符：

```yaml
OPENAI_COMPATIBLE_BASE_URL: "https://你的LLM地址/v1"
OPENAI_COMPATIBLE_MODEL: "你的模型名称"
```

其余配置项保持默认即可，生产调优时再改。

#### Step 2 — Ingress 域名

编辑 `deploy/k8s/ingress.yaml`，替换域名：

```yaml
- host: finance-advance.你的域名.com
```

---

## 4. 构建镜像

### 4.1 本地构建（用于本地 k3s）

```bash
# 进入项目根目录
cd /path/to/finance_advance

# 构建 feishu-bot（镜像最大，约 1.5-2 GB，含 transformers）
docker build -f deploy/docker/Dockerfile.feishu-bot -t feishu-bot:local .

# 构建 web-server（约 1.5-2 GB）
docker build -f deploy/docker/Dockerfile.web-server -t web-server:local .

# 构建 a-share-mcp（最小，约 300 MB）
docker build -f deploy/docker/Dockerfile.a-share-mcp -t a-share-mcp:local .

# 可选：构建飞书前端
docker build -f deploy/docker/Dockerfile.feishu-web -t feishu-web:local .
```

### 4.2 导入到 k3s

k3s 使用自己的 containerd，不能直接用 Docker 镜像，需要导入：

```bash
# 逐个导入
docker save feishu-bot:local | sudo k3s ctr images import -
docker save web-server:local | sudo k3s ctr images import -
docker save a-share-mcp:local | sudo k3s ctr images import -

# 验证镜像已导入
sudo k3s ctr images list | grep local
```

如果使用 minikube 或独立 Docker，则可以用 `imagePullPolicy: Never` 或推送到本地 registry。

### 4.3 修改 Deployment 中的镜像引用

由于是本地构建，编辑三个 Deployment 文件中的镜像：

- `deploy/k8s/feishu-bot/deployment.yaml` → `image: feishu-bot:local`
- `deploy/k8s/web-server/deployment.yaml` → `image: web-server:local`
- `deploy/k8s/a-share-mcp/deployment.yaml` → `image: a-share-mcp:local`

并将 `imagePullPolicy` 改为 `Never`：

```yaml
image: feishu-bot:local
imagePullPolicy: Never
```

> 如果推送到 GitHub Container Registry，保持原来的 `ghcr.io/...` 格式，详见 [第 4.4 节](#44-使用-github-container-registry推荐) 。

### 4.4 使用 GitHub Container Registry（推荐生产）

Push 到 GitHub `main` 分支自动触发构建，或手动推送：

```bash
# 登录 GHCR
echo "$GITHUB_TOKEN" | docker login ghcr.io -u 你的用户名 --password-stdin

# 为本地镜像打 tag
docker tag feishu-bot:local ghcr.io/你的用户名/finance_advance/feishu-bot:latest
docker tag web-server:local ghcr.io/你的用户名/finance_advance/web-server:latest
docker tag a-share-mcp:local ghcr.io/你的用户名/finance_advance/a-share-mcp:latest

# 推送
docker push ghcr.io/你的用户名/finance_advance/feishu-bot:latest
docker push ghcr.io/你的用户名/finance_advance/web-server:latest
docker push ghcr.io/你的用户名/finance_advance/a-share-mcp:latest
```

然后在 Deployment 中替换 `your-org` 为实际 GitHub 用户名。

---

## 5. 部署到 K8s

### 5.1 创建 Namespace + ConfigMap

```bash
# 进入项目根目录
cd /path/to/finance_advance

# 创建命名空间
kubectl apply -f deploy/k8s/namespace.yaml

# 创建 ConfigMap（确认已编辑占位符）
kubectl apply -f deploy/k8s/configmap.yaml
```

### 5.2 创建 Secret（注入真实密钥）

**方式一：命令行（推荐）**

```bash
kubectl -n finance-advance create secret generic finance-advance-secret \
  --from-literal=OPENAI_COMPATIBLE_API_KEY='sk-你的API密钥' \
  --from-literal=FEISHU_APP_ID='cli_你的AppID' \
  --from-literal=FEISHU_APP_SECRET='你的AppSecret' \
  --from-literal=FEISHU_BITABLE_APP_TOKEN='你的BitableToken' \
  --from-literal=FEISHU_BOT_DEFAULT_CHAT_ID='oc_你的ChatID' \
  --from-literal=FEISHU_EVENT_VERIFY_TOKEN='' \
  --from-literal=FEISHU_EVENT_ENCRYPT_KEY=''
```

**方式二：编辑模板文件**

```bash
# 复制模板
cp deploy/k8s/secret.template.yaml deploy/k8s/secret.yaml

# 编辑 secret.yaml，替换所有 REPLACE_ME
vim deploy/k8s/secret.yaml

# 应用
kubectl apply -f deploy/k8s/secret.yaml

# 立即删除明文本地文件
rm deploy/k8s/secret.yaml
```

> **强烈建议**：不要将含真实密钥的 YAML 文件留在磁盘或提交到 Git。

**验证 Secret 已正确创建：**

```bash
kubectl -n finance-advance get secret finance-advance-secret -o jsonpath='{.data.OPENAI_COMPATIBLE_API_KEY}' | base64 -d
```

### 5.3 部署所有服务

```bash
# 全部部署
kubectl apply -f deploy/k8s/feishu-bot/
kubectl apply -f deploy/k8s/web-server/
kubectl apply -f deploy/k8s/a-share-mcp/
kubectl apply -f deploy/k8s/ingress.yaml
```

### 5.4 等待就绪

```bash
# 查看所有 Pod
kubectl -n finance-advance get pods -w

# 期待输出：
# NAME                          READY   STATUS    RESTARTS   AGE
# a-share-mcp-xxxxxxxxx-xxxxx   1/1     Running   0          30s
# feishu-bot-xxxxxxxxx-xxxxx    1/1     Running   0          30s
# web-server-xxxxxxxxx-xxxxx    1/1     Running   0          30s
```

---

## 6. 验证部署

### 6.1 健康检查

```bash
# 方式一：通过 Ingress（如果已配置）
curl http://<节点IP>/health                  # → {"status":"ok"}
curl http://<节点IP>/api/health              # → {"status":"ok"}

# 方式二：端口转发到本地
kubectl -n finance-advance port-forward svc/feishu-bot 8080:8080 &
curl http://localhost:8080/health             # → {"status":"ok"}
kill %1

kubectl -n finance-advance port-forward svc/web-server 8001:8001 &
curl http://localhost:8001/api/health         # → {"status":"ok"}
kill %1

# MCP 服务使用 TCP 探活
kubectl -n finance-advance port-forward svc/a-share-mcp 7999:7999 &
# TCP 连接测试（Ctrl+C 退出）
timeout 3 bash -c 'echo >/dev/tcp/localhost/7999' && echo "MCP OK" || echo "MCP FAIL"
kill %1
```

### 6.2 查看日志

```bash
# 各服务日志
kubectl -n finance-advance logs deploy/feishu-bot --tail=50 -f
kubectl -n finance-advance logs deploy/web-server --tail=50 -f
kubectl -n finance-advance logs deploy/a-share-mcp --tail=50 -f
```

### 6.3 验证 MCP 连通性

检查 feishu-bot 日志中 MCP 连接是否成功：

```bash
kubectl -n finance-advance logs deploy/feishu-bot | grep -i "mcp\|sse\|connect"
```

预期看到 MCP 工具注册成功的日志。

### 6.4 端到端测试

**测试 Web 聊天：**

```bash
curl -X POST http://<节点IP>/api/chat \
  -H "Content-Type: application/json" \
  -d '{"question": "分析贵州茅台(600519)"}'
```

**测试飞书 Bot 回调：**

```bash
# 模拟飞书 URL 验证
curl -X POST http://<节点IP>/feishu/events \
  -H "Content-Type: application/json" \
  -d '{"type":"url_verification","challenge":"test123"}'
# 预期返回: {"challenge":"test123"}
```

---

## 7. 飞书 Webhook 公网暴露

飞书要求回调地址必须是 **HTTPS 公网可达 URL**。

### 方案 A：Cloudflare Tunnel（开发环境推荐，免费）

```bash
# 安装 cloudflared
curl -L https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 \
    -o cloudflared
chmod +x cloudflared
sudo mv cloudflared /usr/local/bin/

# 创建隧道
cloudflared tunnel login    # 绑定域名
cloudflared tunnel create finance-advance

# 编辑配置 ~/.cloudflared/config.yml
cat > ~/.cloudflared/config.yml << 'EOF'
tunnel: <tunnel-id>
credentials-file: /home/$USER/.cloudflared/<tunnel-id>.json

ingress:
  - hostname: finance-advance.yourdomain.com
    service: http://localhost:80
  - service: http_status:404
EOF

# 启动（作为 systemd 服务）
cloudflared tunnel route dns finance-advance finance-advance.yourdomain.com
cloudflared --config ~/.cloudflared/config.yml service install
systemctl start cloudflared
```

飞书事件回调 URL 填入：`https://finance-advance.yourdomain.com/feishu/events`

### 方案 B：Nginx Ingress + Cert-Manager（有公网 IP）

```bash
# 安装 cert-manager
kubectl apply -f https://github.com/cert-manager/cert-manager/releases/latest/download/cert-manager.yaml

# 取消 ingress.yaml 中 TLS 部分的注释
# 然后重新应用:
kubectl apply -f deploy/k8s/ingress.yaml
```

### 方案 C：frp 内网穿透（有公网跳板机）

```ini
# frpc.ini
[feishu-webhook]
type = https
local_ip = 127.0.0.1
local_port = 80
custom_domains = finance-advance.yourdomain.com
```

---

## 8. 常用运维命令

```bash
# ── 查看状态 ──
kubectl -n finance-advance get all                    # 所有资源
kubectl -n finance-advance get pods -o wide            # Pod 详情（含 IP）
kubectl -n finance-advance describe pod <pod-name>     # Pod 详细事件

# ── 日志 ──
kubectl -n finance-advance logs deploy/feishu-bot --tail=100
kubectl -n finance-advance logs deploy/feishu-bot --tail=100 -f   # 实时跟踪
kubectl -n finance-advance logs deploy/feishu-bot --previous       # 上一个崩溃的容器日志

# ── 进入容器调试 ──
kubectl -n finance-advance exec -it deploy/feishu-bot -- bash
kubectl -n finance-advance exec -it deploy/a-share-mcp -- python -c "import baostock; print(baostock.__version__)"

# ── 重启与缩放 ──
kubectl -n finance-advance rollout restart deploy/feishu-bot       # 滚动重启
kubectl -n finance-advance scale deploy/feishu-bot --replicas=0    # 停止
kubectl -n finance-advance scale deploy/feishu-bot --replicas=1    # 启动

# ── 更新镜像 ──
kubectl -n finance-advance set image deploy/feishu-bot feishu-bot=feishu-bot:local-v2

# ── 配置与密钥 ──
kubectl -n finance-advance get configmap finance-advance-config -o yaml    # 查看完整 ConfigMap
kubectl -n finance-advance edit configmap finance-advance-config           # 在线编辑
kubectl -n finance-advance describe secret finance-advance-secret          # 查看 Secret 元信息

# ── 资源使用 ──
kubectl -n finance-advance top pods      # CPU/内存使用（需安装 metrics-server）
kubectl -n finance-advance top nodes

# ── 完全卸载 ──
kubectl delete namespace finance-advance
```

---

## 9. 故障排查

### 9.1 Pod 启动失败

```bash
kubectl -n finance-advance describe pod <pod-name>
```

常见原因：

| 错误 | 原因 | 解决 |
|------|------|------|
| `ImagePullBackOff` | 镜像未导入或拉取失败 | 检查 `docker save` 是否成功导入；检查 `imagePullPolicy` |
| `CrashLoopBackOff` | 进程启动后退出 | 查看日志 `kubectl logs` |
| `ConfigMap not found` | ConfigMap 未创建 | `kubectl apply -f deploy/k8s/configmap.yaml` |
| `Secret not found` | Secret 未创建 | 执行 5.2 节创建 Secret |
| `OOMKilled` | 内存不足 | 增大 `resources.limits.memory` |

### 9.2 MCP 服务连接失败

```bash
# 检查 MCP Pod 是否就绪
kubectl -n finance-advance get pods -l app=a-share-mcp

# 测试内部 DNS 解析
kubectl -n finance-advance exec -it deploy/feishu-bot -- \
  python -c "import socket; print(socket.gethostbyname('a-share-mcp'))"

# 测试 HTTP 连接
kubectl -n finance-advance exec -it deploy/feishu-bot -- \
  python -c "import urllib.request; urllib.request.urlopen('http://a-share-mcp:7999/sse', timeout=5)"
```

### 9.3 LLM 调用失败

```bash
# 检查 API 密钥是否正确
kubectl -n finance-advance exec -it deploy/feishu-bot -- env | grep OPENAI

# 手动测试 API 连通性
kubectl -n finance-advance exec -it deploy/feishu-bot -- \
  python -c "
import os, requests
r = requests.post(
    os.getenv('OPENAI_COMPATIBLE_BASE_URL') + '/chat/completions',
    headers={'Authorization': 'Bearer ' + os.getenv('OPENAI_COMPATIBLE_API_KEY')},
    json={'model': os.getenv('OPENAI_COMPATIBLE_MODEL'), 'messages': [{'role':'user','content':'hi'}]},
    timeout=10
)
print(r.status_code, r.text[:200])
"
```

### 9.4 飞书 Bot 无响应

1. 确认飞书开发者后台 **事件订阅** URL 正确，且验证通过
2. 检查 Ingress 路由是否正确：
   ```bash
   curl http://<节点IP>/feishu/events -X POST -H "Content-Type: application/json" -d '{"challenge":"test","type":"url_verification"}'
   ```
3. 查看 feishu-bot 日志是否有收到事件：
   ```bash
   kubectl -n finance-advance logs deploy/feishu-bot --tail=50
   ```

### 9.5 容器内路径问题

如果日志中出现 `FileNotFoundError` 或路径相关错误：

```bash
# 进入容器确认目录结构
kubectl -n finance-advance exec -it deploy/feishu-bot -- ls -la /app
kubectl -n finance-advance exec -it deploy/feishu-bot -- ls -la /app/Financial-MCP-Agent
```

确认 `FINANCIAL_AGENT_ROOT` 环境变量：
```bash
kubectl -n finance-advance exec -it deploy/feishu-bot -- env | grep -i root
```
