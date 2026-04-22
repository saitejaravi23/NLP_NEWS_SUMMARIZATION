import argparse
import os
import inspect
from typing import Any

import torch
from datasets import load_dataset
from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
from transformers import (
    AutoModelForCausalLM,
    AutoTokenizer,
    BitsAndBytesConfig,
    DataCollatorForSeq2Seq,
    Trainer,
    TrainingArguments,
)


PROMPT_TEMPLATE = (
    "Summarize the following news article in 3-4 concise bullet points.\n\n"
    "Article:\n{article}\n\n"
    "Summary:\n"
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fine-tune Gemma 2 2B for CNN/DailyMail summarization using LoRA/QLoRA.")
    parser.add_argument("--train-file", required=True, help="Path to train.csv")
    parser.add_argument("--validation-file", required=True, help="Path to validation.csv")
    parser.add_argument("--model-id", default="google/gemma-2-2b", help="HF model id")
    parser.add_argument("--output-dir", default="artifacts/gemma2-cnn-dm", help="Output directory")
    parser.add_argument("--hf-token", default=os.environ.get("HF_TOKEN", ""), help="Hugging Face token")
    parser.add_argument("--max-source-length", type=int, default=1024)
    parser.add_argument("--max-target-length", type=int, default=192)
    parser.add_argument("--num-train-epochs", type=float, default=1.0)
    parser.add_argument("--learning-rate", type=float, default=2e-4)
    parser.add_argument("--train-batch-size", type=int, default=1)
    parser.add_argument("--eval-batch-size", type=int, default=1)
    parser.add_argument("--gradient-accumulation-steps", type=int, default=8)
    parser.add_argument("--max-train-samples", type=int, default=2000)
    parser.add_argument("--max-val-samples", type=int, default=400)
    parser.add_argument("--use-4bit", action="store_true", help="Enable QLoRA 4-bit quantization")
    parser.add_argument("--no-use-4bit", dest="use_4bit", action="store_false")
    parser.set_defaults(use_4bit=True)
    return parser.parse_args()


def build_quant_config(use_4bit: bool) -> BitsAndBytesConfig | None:
    if not use_4bit:
        return None

    try:
        import bitsandbytes  # noqa: F401
    except Exception as exc:
        raise RuntimeError(
            "--use-4bit requires bitsandbytes. Install it or run with --no-use-4bit."
        ) from exc

    if not torch.cuda.is_available():
        raise RuntimeError("--use-4bit requires CUDA GPU. Run with --no-use-4bit on CPU.")

    return BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=torch.bfloat16,
        bnb_4bit_use_double_quant=True,
    )


def tokenize_example(example: dict[str, Any], tokenizer: AutoTokenizer, max_source_len: int, max_target_len: int) -> dict[str, Any]:
    article = str(example.get("article", "") or "").strip()
    highlights = str(example.get("highlights", "") or "").strip()

    prompt = PROMPT_TEMPLATE.format(article=article)

    prompt_ids = tokenizer(
        prompt,
        add_special_tokens=False,
        truncation=True,
        max_length=max_source_len,
    )["input_ids"]

    target_ids = tokenizer(
        highlights,
        add_special_tokens=False,
        truncation=True,
        max_length=max_target_len,
    )["input_ids"]

    eos = [tokenizer.eos_token_id] if tokenizer.eos_token_id is not None else []
    input_ids = prompt_ids + target_ids + eos
    labels = ([-100] * len(prompt_ids)) + target_ids + eos

    return {
        "input_ids": input_ids,
        "attention_mask": [1] * len(input_ids),
        "labels": labels,
    }


def main() -> None:
    args = parse_args()

    if not os.path.exists(args.train_file):
        raise FileNotFoundError(f"Train file not found: {args.train_file}")
    if not os.path.exists(args.validation_file):
        raise FileNotFoundError(f"Validation file not found: {args.validation_file}")

    if "HF_TOKEN" not in os.environ and not args.hf_token:
        print("[WARN] HF token not set. If the model is gated, set HF_TOKEN before training.")

    dataset = load_dataset(
        "csv",
        data_files={"train": args.train_file, "validation": args.validation_file},
    )

    if args.max_train_samples > 0:
        dataset["train"] = dataset["train"].select(range(min(args.max_train_samples, len(dataset["train"]))))
    if args.max_val_samples > 0:
        dataset["validation"] = dataset["validation"].select(range(min(args.max_val_samples, len(dataset["validation"]))))

    tokenizer = AutoTokenizer.from_pretrained(args.model_id, token=args.hf_token or None)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    quant_config = build_quant_config(args.use_4bit)
    dtype = torch.bfloat16 if torch.cuda.is_available() else torch.float32

    model = AutoModelForCausalLM.from_pretrained(
        args.model_id,
        token=args.hf_token or None,
        quantization_config=quant_config,
        torch_dtype=dtype,
        device_map="auto" if torch.cuda.is_available() else None,
    )

    if args.use_4bit:
        model = prepare_model_for_kbit_training(model)

    lora_config = LoraConfig(
        r=16,
        lora_alpha=32,
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    )
    model = get_peft_model(model, lora_config)

    tokenized = dataset.map(
        lambda ex: tokenize_example(ex, tokenizer, args.max_source_length, args.max_target_length),
        remove_columns=dataset["train"].column_names,
    )

    data_collator = DataCollatorForSeq2Seq(
        tokenizer=tokenizer,
        model=model,
        label_pad_token_id=-100,
        pad_to_multiple_of=8 if torch.cuda.is_available() else None,
    )

    ta_signature = inspect.signature(TrainingArguments.__init__).parameters
    ta_kwargs = {
        "output_dir": args.output_dir,
        "learning_rate": args.learning_rate,
        "num_train_epochs": args.num_train_epochs,
        "per_device_train_batch_size": args.train_batch_size,
        "per_device_eval_batch_size": args.eval_batch_size,
        "gradient_accumulation_steps": args.gradient_accumulation_steps,
        "save_strategy": "epoch",
        "logging_steps": 20,
        "report_to": "none",
        "bf16": torch.cuda.is_available(),
        "fp16": False,
        "remove_unused_columns": False,
        "load_best_model_at_end": False,
    }

    # Transformers compatibility: some versions use eval_strategy instead of evaluation_strategy.
    if "evaluation_strategy" in ta_signature:
        ta_kwargs["evaluation_strategy"] = "epoch"
    elif "eval_strategy" in ta_signature:
        ta_kwargs["eval_strategy"] = "epoch"

    training_args = TrainingArguments(**ta_kwargs)

    trainer = Trainer(
        model=model,
        args=training_args,
        train_dataset=tokenized["train"],
        eval_dataset=tokenized["validation"],
        tokenizer=tokenizer,
        data_collator=data_collator,
    )

    trainer.train()

    os.makedirs(args.output_dir, exist_ok=True)
    model.save_pretrained(args.output_dir)
    tokenizer.save_pretrained(args.output_dir)

    print(f"Saved Gemma fine-tuned adapter/model to: {args.output_dir}")


if __name__ == "__main__":
    main()
