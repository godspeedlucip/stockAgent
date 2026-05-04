from multitask_trainer import RunConfig, TaskConfig, train_task


def main():
    task = TaskConfig(
        task_name="sentiment",
        csv_path="nasdaq_news_sentiment/sentiment_deepseek_new_cleaned_nasdaq_news_full.csv",
        text_col="Lsa_summary",
        label_col="sentiment_deepseek",
        stock_col="Stock_symbol",
        output_dir="./qwen_sentiment_model",
        prompt_template_path="prompts/training/sentiment_template.txt",
        model_name="/root/code/Finance/Qwen",
    )
    run_cfg = RunConfig()
    train_task(task, run_cfg)


if __name__ == "__main__":
    main()
