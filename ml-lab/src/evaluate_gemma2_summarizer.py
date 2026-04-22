import argparse
import json
import os
from datetime import datetime, timezone

import evaluate
import torch
from datasets import load_dataset
from peft import AutoPeftModelForCausalLM
from transformers import AutoModelForCausalLM, AutoTokenizer


PROMPT_TEMPLATE = (
    "Summarize the following news article in 3-4 concise bullet points.\n\n"
    "Article:\n{article}\n\n"
    "Summary:\n"
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Evaluate Gemma summarizer with ROUGE and qualitative samples.")
    parser.add_argument("--test-file", required=True, help="Path to test.csv")
    parser.add_argument("--adapter-dir", default="", help="Fine-tuned adapter/model directory")
    parser.add_argument("--base-model-id", default="google/gemma-2-2b", help="Base model id")
    parser.add_argument("--hf-token", default=os.environ.get("HF_TOKEN", ""), help="HF token")
    parser.add_argument("--max-eval-samples", type=int, default=200)
    parser.add_argument("--max-input-length", type=int, default=1024)
    parser.add_argument("--max-new-tokens", type=int, default=192)
    parser.add_argument("--num-beams", type=int, default=1)
    parser.add_argument("--temperature", type=float, default=0.0)
    parser.add_argument("--qualitative-samples", type=int, default=10)
    parser.add_argument("--log-every", type=int, default=10, help="Print progress every N evaluated samples")
    parser.add_argument("--output-dir", default="artifacts/eval", help="Output directory")
    return parser.parse_args()


def load_model_tokenizer(adapter_dir: str, base_model_id: str, token: str):
    # For LoRA/PEFT checkpoints, tokenizer should come from base model.
    tokenizer = AutoTokenizer.from_pretrained(base_model_id, token=token or None)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    if torch.cuda.is_available():
        use_bf16 = bool(getattr(torch.cuda, "is_bf16_supported", lambda: False)())
        dtype = torch.bfloat16 if use_bf16 else torch.float16
    else:
        dtype = torch.float32

    if adapter_dir and os.path.exists(adapter_dir):
        print(f"[INFO] Loading adapter checkpoint from: {adapter_dir}")
        model = AutoPeftModelForCausalLM.from_pretrained(
            adapter_dir,
            token=token or None,
            torch_dtype=dtype,
            device_map="auto" if torch.cuda.is_available() else None,
            low_cpu_mem_usage=True,
        )
    else:
        print(f"[INFO] Loading base model (no local adapter found): {base_model_id}")
        model = AutoModelForCausalLM.from_pretrained(
            base_model_id,
            token=token or None,
            torch_dtype=dtype,
            device_map="auto" if torch.cuda.is_available() else None,
            low_cpu_mem_usage=True,
        )

    model.eval()
    return model, tokenizer


def generate_summary(model, tokenizer, article: str, max_input_length: int, max_new_tokens: int, num_beams: int, temperature: float) -> str:
    prompt = PROMPT_TEMPLATE.format(article=article)
    inputs = tokenizer(
        prompt,
        return_tensors="pt",
        truncation=True,
        max_length=max_input_length,
    )

    # With accelerate/device_map sharding, manually forcing tensors to model.device
    # can cause cross-device issues. Let HF handle placement when sharded.
    if torch.cuda.is_available() and not hasattr(model, "hf_device_map"):
        inputs = {k: v.to(model.device) for k, v in inputs.items()}

    with torch.no_grad():
        output_ids = model.generate(
            **inputs,
            max_new_tokens=max_new_tokens,
            do_sample=temperature > 0,
            temperature=temperature if temperature > 0 else None,
            num_beams=num_beams,
            eos_token_id=tokenizer.eos_token_id,
            pad_token_id=tokenizer.pad_token_id,
        )

    generated = tokenizer.decode(output_ids[0], skip_special_tokens=True)
    if "Summary:" in generated:
        return generated.split("Summary:", 1)[1].strip()
    return generated.strip()


def main() -> None:
    args = parse_args()

    print("[INFO] Starting Gemma evaluation...")
    if torch.cuda.is_available():
        print(f"[INFO] CUDA available: {torch.cuda.get_device_name(0)}")
    else:
        print("[WARN] CUDA not available; evaluation will run on CPU.")

    dataset = load_dataset("csv", data_files={"test": args.test_file})["test"]
    if args.max_eval_samples > 0:
        dataset = dataset.select(range(min(args.max_eval_samples, len(dataset))))
    print(f"[INFO] Loaded test rows: {len(dataset)}")

    model, tokenizer = load_model_tokenizer(args.adapter_dir, args.base_model_id, args.hf_token)
    rouge = evaluate.load("rouge")

    predictions = []
    references = []
    qualitative_rows = []

    for idx, row in enumerate(dataset):
        article = str(row.get("article", "") or "").strip()
        reference = str(row.get("highlights", "") or "").strip()
        if not article or not reference:
            continue

        try:
            pred = generate_summary(
                model=model,
                tokenizer=tokenizer,
                article=article,
                max_input_length=args.max_input_length,
                max_new_tokens=args.max_new_tokens,
                num_beams=args.num_beams,
                temperature=args.temperature,
            )
        except Exception as exc:
            print(f"[WARN] sample {idx} generation failed: {exc}")
            continue

        predictions.append(pred)
        references.append(reference)

        if len(qualitative_rows) < args.qualitative_samples:
            qualitative_rows.append(
                {
                    "index": idx,
                    "article_preview": article[:700],
                    "reference": reference,
                    "prediction": pred,
                }
            )

        if len(predictions) % max(args.log_every, 1) == 0:
            print(f"[INFO] Progress: {len(predictions)}/{len(dataset)} evaluated")

    if not predictions:
        raise RuntimeError("No valid evaluation samples found in test set.")

    scores = rouge.compute(predictions=predictions, references=references, use_stemmer=True)

    os.makedirs(args.output_dir, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")

    report = {
        "timestamp_utc": timestamp,
        "adapter_dir": args.adapter_dir,
        "base_model_id": args.base_model_id,
        "eval_samples": len(predictions),
        "rouge": {
            "rouge1": scores.get("rouge1", 0.0),
            "rouge2": scores.get("rouge2", 0.0),
            "rougeL": scores.get("rougeL", 0.0),
            "rougeLsum": scores.get("rougeLsum", 0.0),
        },
    }

    metrics_path = os.path.join(args.output_dir, f"gemma_eval_metrics_{timestamp}.json")
    qual_path = os.path.join(args.output_dir, f"gemma_eval_qualitative_{timestamp}.json")

    with open(metrics_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    with open(qual_path, "w", encoding="utf-8") as f:
        json.dump(qualitative_rows, f, indent=2, ensure_ascii=False)

    print(json.dumps(report, indent=2))
    print(f"Saved metrics: {metrics_path}")
    print(f"Saved qualitative samples: {qual_path}")


if __name__ == "__main__":
    main()
