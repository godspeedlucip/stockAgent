import argparse
import re

import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer


PROMPTS = {
    "sentiment": """System: You are a financial sentiment expert. Score 1-5 where 1 is negative and 5 is positive.

User: News to Stock Symbol -- AAPL: Apple (AAPL) increase 22%
Assistant: 5

User: News to Stock Symbol -- AAPL: Apple (AAPL) price decreased 30%
Assistant: 1

User: News to Stock Symbol -- AAPL: Apple (AAPL) announced iPhone 15
Assistant: 4

User: News to Stock Symbol -- {stock_symbol}: {text}
Assistant:""",
    "risk": """System: You are a financial risk expert. Score risk 1-5 where 1 is very low risk and 5 is very high risk.

User: News to Stock Symbol -- AAPL: Apple (AAPL) increases 22%
Assistant: 3

User: News to Stock Symbol -- AAPL: Apple (AAPL) price decreased 30%
Assistant: 4

User: News to Stock Symbol -- AAPL: Apple (AAPL) announced iPhone 15
Assistant: 3

User: News to Stock Symbol -- {stock_symbol}: {text}
Assistant:""",
}


def parse_args():
    parser = argparse.ArgumentParser(description="Run local inference with Qwen base + LoRA adapter.")
    parser.add_argument("--task", choices=["sentiment", "risk"], required=True)
    parser.add_argument("--base-model", required=True, help="Path to base model folder, e.g. ./Qwen")
    parser.add_argument("--adapter", required=True, help="Path to LoRA output folder")
    parser.add_argument("--text", required=True, help="Input news text")
    parser.add_argument("--stock-symbol", default="STOCK")
    parser.add_argument("--max-new-tokens", type=int, default=8)
    parser.add_argument("--load-in-8bit", action="store_true", help="Use 8-bit loading to reduce VRAM")
    return parser.parse_args()


def detect_dtype():
    if torch.cuda.is_available():
        return torch.float16
    return torch.float32


def load_model(base_model_path: str, adapter_path: str, load_in_8bit: bool):
    try:
        tokenizer = AutoTokenizer.from_pretrained(adapter_path)
    except Exception:
        tokenizer = AutoTokenizer.from_pretrained(base_model_path)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    dtype = detect_dtype()
    model_kwargs = {"device_map": "auto"}

    if load_in_8bit:
        model_kwargs["load_in_8bit"] = True
    else:
        model_kwargs["torch_dtype"] = dtype

    base_model = AutoModelForCausalLM.from_pretrained(base_model_path, **model_kwargs)
    model = PeftModel.from_pretrained(base_model, adapter_path)
    model.eval()
    return model, tokenizer


def build_prompt(task: str, text: str, stock_symbol: str):
    return PROMPTS[task].format(stock_symbol=stock_symbol, text=text)


def extract_score(output_text: str):
    # Prefer the number right after the last "Assistant:" marker.
    candidate = output_text.split("Assistant:")[-1].strip()
    m = re.search(r"\b([1-5])\b", candidate)
    if m:
        return int(m.group(1))

    # Fallback: search globally.
    m = re.search(r"\b([1-5])\b", output_text)
    if m:
        return int(m.group(1))
    return None


def main():
    args = parse_args()

    model, tokenizer = load_model(args.base_model, args.adapter, args.load_in_8bit)
    prompt = build_prompt(args.task, args.text, args.stock_symbol)
    inputs = tokenizer(prompt, return_tensors="pt", truncation=True, max_length=512)
    inputs = {k: v.to(model.device) for k, v in inputs.items()}

    with torch.no_grad():
        outputs = model.generate(
            **inputs,
            do_sample=False,
            max_new_tokens=args.max_new_tokens,
            temperature=0.1,
            pad_token_id=tokenizer.eos_token_id,
        )

    decoded = tokenizer.decode(outputs[0], skip_special_tokens=True)
    score = extract_score(decoded)

    print(f"task={args.task}")
    print(f"stock_symbol={args.stock_symbol}")
    print(f"text={args.text}")
    print(f"predicted_score={score}")
    print("raw_output_tail=" + decoded[-300:])


if __name__ == "__main__":
    main()
