# Engineering Baseline

## Local quick check

```bash
pip install -r requirements-dev.txt
python -m compileall -q .
python -m py_compile \
  multitask_trainer.py \
  evaluation_pipeline.py \
  train_qwen_sentiment.py \
  train_qwen_risk.py \
  a-share-mcp-is-just-i-need/src/baostock_data_source.py \
  a-share-mcp-is-just-i-need/src/tools/reliability.py \
  a-share-mcp-is-just-i-need/src/ai/structured_output.py \
  Financial-MCP-Agent/src/utils/execution_logger.py
```

## CI

GitHub Actions workflow:
- `.github/workflows/python-ci.yml`
