import argparse
import os
import subprocess
import sys


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run staged Gemma training with evaluation after each stage.")
    parser.add_argument("--train-file", required=True)
    parser.add_argument("--validation-file", required=True)
    parser.add_argument("--test-file", required=True)
    parser.add_argument("--model-id", default="google/gemma-2-2b")
    parser.add_argument("--output-root", default="artifacts/gemma-staged")
    parser.add_argument("--stages", default="500,2000,8000", help="Comma-separated train sample sizes")
    parser.add_argument("--val-samples", type=int, default=400)
    parser.add_argument("--eval-samples", type=int, default=200)
    parser.add_argument("--epochs", type=float, default=1.0)
    parser.add_argument("--use-4bit", action="store_true")
    parser.add_argument("--no-use-4bit", dest="use_4bit", action="store_false")
    parser.set_defaults(use_4bit=True)
    return parser.parse_args()


def run_cmd(command: list[str]) -> None:
    print("[RUN]", " ".join(command))
    completed = subprocess.run(command)
    if completed.returncode != 0:
        raise RuntimeError(f"Command failed: {' '.join(command)}")


def main() -> None:
    args = parse_args()
    os.makedirs(args.output_root, exist_ok=True)

    stages = [int(s.strip()) for s in args.stages.split(",") if s.strip()]
    if not stages:
        raise ValueError("No stages provided.")

    for stage_size in stages:
        stage_name = f"stage_{stage_size}"
        stage_dir = os.path.join(args.output_root, stage_name)

        train_cmd = [
            sys.executable,
            "src/train_gemma2_summarizer.py",
            "--train-file",
            args.train_file,
            "--validation-file",
            args.validation_file,
            "--model-id",
            args.model_id,
            "--output-dir",
            stage_dir,
            "--num-train-epochs",
            str(args.epochs),
            "--max-train-samples",
            str(stage_size),
            "--max-val-samples",
            str(args.val_samples),
        ]
        train_cmd.append("--use-4bit" if args.use_4bit else "--no-use-4bit")

        eval_cmd = [
            sys.executable,
            "src/evaluate_gemma2_summarizer.py",
            "--test-file",
            args.test_file,
            "--adapter-dir",
            stage_dir,
            "--base-model-id",
            args.model_id,
            "--max-eval-samples",
            str(args.eval_samples),
            "--output-dir",
            os.path.join(stage_dir, "eval"),
        ]

        print(f"\n=== Stage {stage_size} ===")
        run_cmd(train_cmd)
        run_cmd(eval_cmd)

    print("\nAll stages completed.")


if __name__ == "__main__":
    main()
