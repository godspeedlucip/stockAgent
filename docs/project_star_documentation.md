# 项目说明文档（STAR）

## 项目背景
该项目是一个面向金融投研场景的智能分析系统，目标是把“数据获取 + 模型训练 + 离线评估 + 多智能体在线分析”串成一条可复用工程链路。项目包含三个核心子域：  
1) 基于新闻文本的情绪/风险多任务训练；  
2) 面向股票分析的 A 股 MCP 工具服务；  
3) 基于 LangGraph 的多智能体分析与报告生成系统。  

随着任务从单点脚本演进为端到端流程，系统暴露出典型问题：训练入口对脏数据敏感、在线工具调用缺少可靠性保护、分析链路缺乏统一日志和质量指标，导致“可运行但难验证、可扩展但难治理”。因此项目重点从“功能可用”升级到“工程可控、质量可追踪、运行可度量”。

## STAR 过程

### 情境（Situation）
- 训练链路依赖 CSV 输入，早期缺少统一契约，容易出现列缺失、标签异常、脏数据混入，导致训练结果不稳定。
- 多智能体分析依赖外部数据工具（MCP），在高频调用和异常场景下需要避免重试风暴、限流击穿和无效重复请求。
- 报告生成链路包含多 Agent 协作（基本面/技术面/估值/新闻/总结），如果缺少标准化执行日志，很难定位失败点和评估输出质量。
- 工程层面需要把本地脚本、模型训练、在线推理和 CI 检查打通，减少“本地可跑，线上不可复现”的风险。

### 任务（Task）
- 建立训练与评估的数据契约，做到输入异常可前置拦截、错误可解释。
- 构建可复用的多任务微调与评估流程，支持时间切分与分组指标分析。
- 设计多智能体工作流，支持并行/串行等多种执行模式，提升不同场景下的吞吐和稳定性。
- 给 MCP 调用链路增加可靠性治理（缓存、限流、重试、熔断），降低外部依赖波动影响。
- 建立统一执行日志与质量指标体系，并接入 CI 烟雾校验，保障迭代质量。

### 行动（Action）
1. 数据契约与输入治理  
在 `multitask_trainer.py` 中实现 `load_task_dataframe` 统一清洗逻辑：必需列校验、文本长度下限、标签数值化/白名单约束、空股票代码兜底；在 `evaluation_pipeline.py` 中实现评估前清洗与标签过滤，若清洗后无有效样本则 fail-fast，避免无效评估继续执行。

2. 多任务训练标准化  
基于 `TaskConfig`/`RunConfig` 抽象训练配置，统一情绪与风险任务入口（`train_qwen_sentiment.py`、`train_qwen_risk.py`）。训练采用 Qwen + LoRA（PEFT）方案，包含可训练参数注入、指令模板渲染、answer-only label mask、Trainer 统一超参，降低任务迁移成本。

3. 离线评估可视化输出  
在 `evaluation_pipeline.py` 中实现按时间切分（比例或指定日期）评估、`accuracy`/`macro_f1`、混淆矩阵、分类报告及按股票分组指标输出（`group_metrics.csv`、`metrics.json`、`metrics.md`），将“模型是否可用”转为可核验产物。

4. MCP 服务与可靠性中间层  
在 `a-share-mcp-is-just-i-need/mcp_server.py` 采用模块化工具注册（行情、财报、指数、宏观、新闻、分析等）；在 `src/tools/reliability.py` 增加统一可靠性执行器，组合 TTL 缓存、速率限制、指数退避重试、熔断恢复，且对确定性错误（无数据/非法输入）避免无意义重试。

5. 多智能体编排与工具收敛  
在 `Financial-MCP-Agent/src/main.py` 基于 LangGraph 构建工作流，支持 `baostock_parallel3` / `parallel` / `serial` / `hybrid` 多执行模式；各 Agent 仅加载所需 MCP 工具（如新闻 Agent 仅请求新闻与交易日相关工具），减少工具误用面；总结 Agent 汇总多路分析并落盘 Markdown 报告。

6. 可观测性与工程基线  
在 `execution_logger.py` 设计每次执行独立目录，沉淀 Agent 执行、LLM 交互、工具调用、质量指标与最终摘要（`EXECUTION_SUMMARY.md`）；在 `.github/workflows/python-ci.yml` 增加编译级 smoke check（`compileall` + `py_compile`），将关键脚本纳入持续校验。

### 结果（Result）
- 系统形成“训练-评估-在线分析”闭环，核心链路均有标准化入口与可追踪输出。
- 在 `Financial-MCP-Agent/logs/20260402_172716_6a42efdb/EXECUTION_SUMMARY.md`（2026-04-02 17:27:16 至 17:30:25）中，单次分析任务完成耗时 `188.45s`，执行 `6` 个 Agent、`5` 次 LLM 交互，关键质量指标为：`Tool Failure Rate=0`、`Invalid Output Rate=0`、`Report Empty Section Rate=0`。
- 在同日另一配置运行 `20260402_144610_6e1f8c7b` 中，总耗时 `3007.80s`，同样保持失败率为 0，说明系统具备“在稳定性保持下做执行策略调优”的工程空间。
- 训练与评估入口新增契约后，输入异常会在早期直接阻断并给出明确错误，避免脏数据进入模型训练或离线指标阶段，提升结果可信度。
- CI 已覆盖关键脚本的语法/编译可用性，降低了跨模块改动造成的基础可运行性回归风险。

## 技术栈与工程关键词
- 框架与编排：LangGraph、LangChain、MCP（FastMCP）
- 模型与训练：Transformers、PEFT(LoRA)、PyTorch
- 数据与评估：Pandas、Scikit-learn、时间切分评估
- 工程治理：Data Contract、Reliability Middleware、Execution Logging、GitHub Actions CI

## 可用于简历的一段话
负责金融智能体项目从训练到在线推理的全链路工程化改造：建立 CSV 数据契约与 fail-fast 机制，落地 Qwen+LoRA 多任务训练与时间切分评估；基于 LangGraph 重构多 Agent 分析流程并接入 A 股 MCP 工具体系；通过缓存/限流/重试/熔断提升工具调用可靠性，并设计执行日志与质量指标体系实现可观测闭环。线上实测单次任务可在 188.45 秒内完成 6 Agent 协作，工具失败率与无效输出率均为 0。
