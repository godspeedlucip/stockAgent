# Feishu 集成 MVP 使用说明

## 1. 安装依赖
```bash
pip install -r requirements.txt
```

## 2. 配置环境变量
复制 `.env.example` 为 `.env`，并至少填写：
- `OPENAI_COMPATIBLE_API_KEY`
- `OPENAI_COMPATIBLE_BASE_URL`
- `OPENAI_COMPATIBLE_MODEL`
- `FEISHU_APP_ID`
- `FEISHU_APP_SECRET`
- `FEISHU_BITABLE_APP_TOKEN`

可选：直接填 5 张表的 `table_id`，不填则按默认中文表名自动解析。

## 3. 启动服务
```bash
uvicorn app.feishu_app:app --host 0.0.0.0 --port 8080 --reload
```

健康检查：
```bash
GET /health
```

飞书事件回调：
```bash
POST /feishu/events
```

## 4. 端到端调用链（MVP）
1. 飞书用户发送消息（如“结合我当前仓位分析一下 300750”）。
2. `app/feishu_app.py` 接收事件，处理 challenge 和 event_id 幂等。
3. 先通过 `FeishuMessenger` 回“已接收，正在分析”。
4. 后台异步执行 `TaskRunner.process_analysis_task`：
   - 从 `user_profile` 按 `feishu_open_id` 找用户
   - 从 `account_snapshot` 取最新快照
   - 从 `holdings` 取快照持仓
   - 解析用户指令（代码/名称/意图）
   - 创建 `analysis_tasks` 记录并置为“执行中”
5. `portfolio_constraints.py` 计算可交易约束（仓位、现金、黑白名单、集中度等）。
6. `analysis_bridge.py` 调用 `Financial-MCP-Agent/src/main.py::run_analysis_workflow`，把 `user_context` 和 `portfolio_constraints` 注入 summary 阶段。
7. 得到结构化建议后：
   - 更新 `analysis_tasks` 为“已完成”
   - 写入 `strategy_advice`
   - 发最终文本回飞书会话。

## 5. 当前 TODO
- `app/feishu_app.py` 中签名校验仅留接口，尚未启用严格验签。
- 股票名到代码目前为规则法，后续可接证券主数据检索。
- 异步执行当前用 FastAPI BackgroundTasks，后续可无缝替换为 Celery/Redis。
