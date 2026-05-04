from multitask_trainer import RunConfig, TaskConfig, train_task


def main():
    task = TaskConfig(
        task_name="risk",
        csv_path="risk_nasdaq/risk_deepseek_cleaned_nasdaq_news_full.csv",
        text_col="Lsa_summary",
        label_col="risk_deepseek",
        stock_col="Stock_symbol",
        output_dir="./qwen_risk_model",
        prompt_template_path="prompts/training/risk_template.txt",
        model_name="/root/code/Finance/Qwen",
    )
    run_cfg = RunConfig()
    train_task(task, run_cfg)


if __name__ == "__main__":
    main()
