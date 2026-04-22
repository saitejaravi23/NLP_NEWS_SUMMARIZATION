# ML Lab: Trust-First News Intelligence

This folder starts your model-first roadmap in the right order:

1. Baseline pipeline (cleaning -> dedup -> clustering -> ranking -> summarization)
2. Lightweight relevance classifier training
3. Confidence and evidence signals for frontend

## Folder Layout

- `src/baseline_pipeline.py`: deterministic baseline pipeline
- `src/train_relevance_classifier.py`: train a lightweight domain relevance classifier
- `src/deduplicate.py`: URL/title near-duplicate utilities
- `src/evaluate_baseline.py`: baseline quality metrics report
- `config/domain_keywords.json`: domain anchors
- `artifacts/`: generated model + reports

## Expected Dataset Format

Input can be `.json` or `.jsonl` records with fields like:
- `title`
- `description` (optional)
- `content` (optional)
- `source` (optional)
- `url` (optional)
- `published` (optional)
- `domain` (optional label for supervised training)

## Quick Start

```bash
cd ml-lab
python -m venv .venv
.venv\\Scripts\\activate
pip install -r requirements.txt
```

### 1) Build baseline output

```bash
python src/baseline_pipeline.py --input "C:\\Users\\varun\\Careerpath\\Careerpath\\data\\datasets\\management_jobs_dataset_v2.json" --domain finance --top-k 20 --output artifacts\\baseline_output.json
```

### 2) Train relevance classifier

```bash
python src/train_relevance_classifier.py --input "path\\to\\labeled_news.json" --text-fields title description content --label-field domain --output-dir artifacts
```

### 3) Evaluate baseline trust metrics

```bash
python src/evaluate_baseline.py --input artifacts\\baseline_output.json --output artifacts\\metrics.json
```

## Initial Success Criteria

- Duplicate URL ratio < 10%
- Unique publisher ratio > 0.5
- Relevance classifier macro F1 >= 0.75
- Non-empty valid source links in > 90% surfaced articles

## Next Integration Step

After this is stable, load `artifacts/relevance_model.joblib` in backend and score each article before clustering.

## Gemma 2 2B Training (CNN/DailyMail)

You confirmed training will use Gemma 2 2B. This repository now includes a dedicated script:

- `src/train_gemma2_summarizer.py`

### Install Gemma training dependencies

```bash
pip install -r requirements-gemma.txt
```

### Important requirements

- Hugging Face access to `google/gemma-2-2b`
- `HF_TOKEN` environment variable for gated model download
- CUDA GPU strongly recommended

PowerShell example:

```powershell
$env:HF_TOKEN="your_hf_token_here"
```

### Train on CNN/DailyMail

```bash
python src/train_gemma2_summarizer.py \
	--train-file "C:\\Users\\varun\\Downloads\\NLP_DOMAIN_BASED NEWS SUMMARIZATION\\cnn_dailymail\\train.csv" \
	--validation-file "C:\\Users\\varun\\Downloads\\NLP_DOMAIN_BASED NEWS SUMMARIZATION\\cnn_dailymail\\validation.csv" \
	--model-id "google/gemma-2-2b" \
	--output-dir artifacts\\gemma2-cnn-dm \
	--num-train-epochs 1 \
	--max-train-samples 2000 \
	--max-val-samples 400 \
	--use-4bit
```

### CPU fallback (slow)

If no supported CUDA setup is available, disable 4-bit mode:

```bash
python src/train_gemma2_summarizer.py --train-file "...\\train.csv" --validation-file "...\\validation.csv" --no-use-4bit
```

## Staged Training and Evaluation (Recommended)

To start small and scale up safely, use staged sample sizes and evaluate after each run.

### 1) Evaluate a trained checkpoint with ROUGE + qualitative samples

```bash
python src/evaluate_gemma2_summarizer.py \
	--test-file "C:\\Users\\varun\\Downloads\\NLP_DOMAIN_BASED NEWS SUMMARIZATION\\cnn_dailymail\\test.csv" \
	--adapter-dir artifacts\\gemma2-cnn-dm \
	--base-model-id "google/gemma-2-2b" \
	--max-eval-samples 200 \
	--qualitative-samples 10 \
	--output-dir artifacts\\eval
```

This writes:
- metrics JSON with ROUGE (`rouge1`, `rouge2`, `rougeL`, `rougeLsum`)
- qualitative JSON with article preview, reference highlights, and model prediction

### 2) Run staged training slices with automatic evaluation after each stage

```bash
python src/run_gemma_staged.py \
	--train-file "C:\\Users\\varun\\Downloads\\NLP_DOMAIN_BASED NEWS SUMMARIZATION\\cnn_dailymail\\train.csv" \
	--validation-file "C:\\Users\\varun\\Downloads\\NLP_DOMAIN_BASED NEWS SUMMARIZATION\\cnn_dailymail\\validation.csv" \
	--test-file "C:\\Users\\varun\\Downloads\\NLP_DOMAIN_BASED NEWS SUMMARIZATION\\cnn_dailymail\\test.csv" \
	--model-id "google/gemma-2-2b" \
	--stages "500,2000,8000" \
	--val-samples 400 \
	--eval-samples 200 \
	--epochs 1 \
	--use-4bit
```

Outputs are saved under:
- `artifacts/gemma-staged/stage_500/`
- `artifacts/gemma-staged/stage_2000/`
- `artifacts/gemma-staged/stage_8000/`

Each stage contains an `eval/` folder with ROUGE and qualitative reports.
