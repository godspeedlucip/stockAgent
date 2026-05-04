# Feishu App 前端页面接入说明

这个仓库已经新增了一套最小可运行的 `前端 + API`：

- 前端：`web/`（React + Vite + react-markdown）
- 后端：`backend_api/`（FastAPI）

## 1) 启动后端 API

```bash
cd backend_api
pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

接口地址：

- `POST http://127.0.0.1:8000/api/stock-assistant`

请求体：

```json
{
  "stockCode": "600519"
}
```

## 2) 启动前端页面

```bash
cd web
npm install
npm run dev
```

浏览器打开：

- `http://127.0.0.1:5173`

说明：开发环境里前端调用 `/api/stock-assistant`，已通过 `vite.config.ts` 代理到 `http://127.0.0.1:8000`。

## 3) 接入你的真实 Feishu 逻辑

在 `backend_api/main.py` 里替换 `run_stock_assistant()` 函数即可。当前函数是占位实现，主要用于打通前后端链路。

## 4) 部署时注意

- 前端若单独部署（如 Vercel/Nginx），把请求地址改成你真实 API 域名。
- 若后端同域部署，可以继续使用相对路径 `/api/stock-assistant`。
