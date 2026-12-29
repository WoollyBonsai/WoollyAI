#!/usr/bin/env python3
"""
Kaggle 2x T4 (16 GB VRAM each) Fine-Tuning Pipeline for openai/whisper-large-v3-turbo
===================================================================================
1. Loads `whisper_manifest.csv` and `whisper_16k/*.wav` from your exported Segment 1 bundle.
2. Evaluates baseline stock Whisper WER on the held-out `val` split.
3. Fine-tunes with PEFT LoRA (multi-GPU DDP ready via `torchrun --nproc_per_node=2`).
4. Logs post-training validation WER improvement.
5. Merges LoRA adapters in `torch.float32` (prevents fp16 rounding drift).
6. Converts the merged model to CTranslate2 FP16 (`faster-whisper` compatible) for Segment 2.

Usage on Kaggle Notebook (2x T4):
  !pip install -q transformers peft accelerate datasets evaluate jiwer soundfile ctranslate2
  !torchrun --nproc_per_node=2 kaggle_train_whisper_lora.py --data-dir /kaggle/input/woolly-voice-dataset
"""

from __future__ import annotations

import argparse
import csv
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
import torch
from datasets import Dataset
from peft import LoraConfig, PeftModel, get_peft_model
from transformers import (
    Seq2SeqTrainer,
    Seq2SeqTrainingArguments,
    WhisperForConditionalGeneration,
    WhisperProcessor,
)
import evaluate


BASE_MODEL_ID = "openai/whisper-large-v3-turbo"


@dataclass
class DataCollatorSpeechSeq2SeqWithPadding:
    processor: Any
    decoder_start_token_id: int

    def __call__(self, features: list[dict[str, Any]]) -> dict[str, torch.Tensor]:
        input_features = [{"input_features": f["input_features"]} for f in features]
        batch = self.processor.feature_extractor.pad(input_features, return_tensors="pt")

        label_features = [{"input_ids": f["labels"]} for f in features]
        labels_batch = self.processor.tokenizer.pad(label_features, return_tensors="pt")
        labels = labels_batch["input_ids"].masked_fill(labels_batch.attention_mask.ne(1), -100)

        if (labels[:, 0] == self.decoder_start_token_id).all().cpu().item():
            labels = labels[:, 1:]

        batch["labels"] = labels
        return batch


def load_manifest_splits(data_dir: Path) -> tuple[list[dict], list[dict]]:
    manifest = data_dir / "whisper_manifest.csv"
    if not manifest.is_file():
        raise FileNotFoundError(f"Missing whisper_manifest.csv in {data_dir}")
    train_rows, val_rows = [], []
    with manifest.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            wav_path = data_dir / row["audio_path"]
            if not wav_path.is_file():
                continue
            item = {"audio_path": str(wav_path), "transcript": row["transcript"].strip()}
            if row["split"].strip() == "val":
                val_rows.append(item)
            else:
                train_rows.append(item)
    if not val_rows and len(train_rows) >= 5:
        # Fallback if user exported without val clips
        val_rows = train_rows[-max(1, len(train_rows) // 10) :]
        train_rows = train_rows[: -len(val_rows)]
    return train_rows, val_rows


def prepare_hf_dataset(rows: list[dict], processor: WhisperProcessor) -> Dataset:
    ds = Dataset.from_list(rows)

    def _map_fn(batch: dict) -> dict:
        audio, sr = sf.read(batch["audio_path"], dtype="float32")
        if sr != 16000:
            raise ValueError(f"Expected 16 kHz audio, got {sr} for {batch['audio_path']}")
        feats = processor.feature_extractor(audio, sampling_rate=16000).input_features[0]
        labels = processor.tokenizer(batch["transcript"]).input_ids
        return {"input_features": feats, "labels": labels}

    return ds.map(_map_fn, remove_columns=ds.column_names)


@torch.no_grad()
def evaluate_wer(model, val_ds: Dataset, processor: WhisperProcessor, device: str) -> float:
    wer_metric = evaluate.load("wer")
    model.eval()
    preds, refs = [], []
    forced_ids = processor.get_decoder_prompt_ids(language="en", task="transcribe")

    for item in val_ds:
        feats = torch.tensor(item["input_features"], dtype=model.dtype).unsqueeze(0).to(device)
        gen_ids = model.generate(input_features=feats, forced_decoder_ids=forced_ids, max_new_tokens=225)
        pred_str = processor.tokenizer.decode(gen_ids[0], skip_special_tokens=True).strip()
        label_ids = [t if t != -100 else processor.tokenizer.pad_token_id for t in item["labels"]]
        ref_str = processor.tokenizer.decode(label_ids, skip_special_tokens=True).strip()
        preds.append(pred_str.lower())
        refs.append(ref_str.lower())

    return float(wer_metric.compute(predictions=preds, references=refs))


def convert_to_ctranslate2(merged_hf_dir: Path, ct2_out_dir: Path) -> None:
    ct2_out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ct2-transformers-converter",
        "--model", str(merged_hf_dir),
        "--output_dir", str(ct2_out_dir),
        "--quantization", "float16",
        "--copy_files", "tokenizer.json", "preprocessor_config.json",
        "--force",
    ]
    print("Converting merged model to CTranslate2 FP16:", " ".join(cmd))
    subprocess.run(cmd, check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Fine-tune Whisper-large-v3-turbo with LoRA on Kaggle 2x T4")
    parser.add_argument("--data-dir", type=Path, required=True, help="Unzipped Kaggle bundle directory")
    parser.add_argument("--output-dir", type=Path, default=Path("./woolly_whisper_outputs"))
    parser.add_argument("--epochs", type=int, default=6)
    parser.add_argument("--batch-size", type=int, default=4)
    parser.add_argument("--lr", type=float, default=1e-4)
    parser.add_argument("--lora-r", type=int, default=16)
    args = parser.parse_args()

    local_rank = int(os.environ.get("LOCAL_RANK", "0"))
    is_main = local_rank == 0

    processor = WhisperProcessor.from_pretrained(BASE_MODEL_ID, language="en", task="transcribe")
    train_rows, val_rows = load_manifest_splits(args.data_dir)
    if is_main:
        print(f"Loaded {len(train_rows)} train clips and {len(val_rows)} val clips.")

    train_ds = prepare_hf_dataset(train_rows, processor)
    val_ds = prepare_hf_dataset(val_rows, processor)

    # Load base model in FP16 for 2x T4 training
    device = f"cuda:{local_rank}" if torch.cuda.is_available() else "cpu"
    base_model = WhisperForConditionalGeneration.from_pretrained(
        BASE_MODEL_ID,
        torch_dtype=torch.float16 if torch.cuda.is_available() else torch.float32,
    )
    base_model.config.forced_decoder_ids = processor.get_decoder_prompt_ids(language="en", task="transcribe")
    base_model.config.suppress_tokens = []
    base_model.config.use_cache = False

    baseline_wer = None
    if is_main and len(val_ds) > 0:
        base_model.to(device)
        baseline_wer = evaluate_wer(base_model, val_ds, processor, device)
        print(f"[Baseline] Stock Whisper Val WER: {baseline_wer * 100:.2f}%")

    lora_cfg = LoraConfig(
        r=args.lora_r,
        lora_alpha=args.lora_r * 2,
        target_modules=["q_proj", "k_proj", "v_proj", "out_proj", "fc1", "fc2"],
        lora_dropout=0.05,
        bias="none",
    )
    model = get_peft_model(base_model, lora_cfg)
    model.enable_input_require_grads()
    if is_main:
        model.print_trainable_parameters()

    wer_metric = evaluate.load("wer")

    def compute_metrics(pred):
        pred_ids = pred.predictions
        label_ids = pred.label_ids
        label_ids[label_ids == -100] = processor.tokenizer.pad_token_id
        pred_str = [s.strip().lower() for s in processor.tokenizer.batch_decode(pred_ids, skip_special_tokens=True)]
        label_str = [s.strip().lower() for s in processor.tokenizer.batch_decode(label_ids, skip_special_tokens=True)]
        return {"wer": 100.0 * wer_metric.compute(predictions=pred_str, references=label_str)}

    lora_dir = args.output_dir / "lora_adapter"
    training_args = Seq2SeqTrainingArguments(
        output_dir=str(args.output_dir / "checkpoints"),
        per_device_train_batch_size=args.batch_size,
        per_device_eval_batch_size=args.batch_size,
        gradient_accumulation_steps=2,
        learning_rate=args.lr,
        warmup_steps=25,
        num_train_epochs=args.epochs,
        fp16=torch.cuda.is_available(),
        gradient_checkpointing=True,
        eval_strategy="epoch",
        save_strategy="epoch",
        predict_with_generate=True,
        generation_max_length=225,
        logging_steps=10,
        load_best_model_at_end=True,
        metric_for_best_model="wer",
        greater_is_better=False,
        ddp_find_unused_parameters=False,
        report_to="none",
    )

    trainer = Seq2SeqTrainer(
        args=training_args,
        model=model,
        train_dataset=train_ds,
        eval_dataset=val_ds,
        data_collator=DataCollatorSpeechSeq2SeqWithPadding(
            processor=processor,
            decoder_start_token_id=base_model.config.decoder_start_token_id,
        ),
        compute_metrics=compute_metrics,
        processing_class=processor.feature_extractor,
    )

    trainer.train()

    if is_main:
        eval_res = trainer.evaluate()
        final_wer = float(eval_res.get("eval_wer", 0.0))
        if baseline_wer is not None:
            print(f"[Summary] Baseline WER: {baseline_wer * 100:.2f}% -> Fine-Tuned WER: {final_wer:.2f}%")

        lora_dir.mkdir(parents=True, exist_ok=True)
        model.save_pretrained(str(lora_dir))
        processor.save_pretrained(str(lora_dir))

        # Merge LoRA weights in float32 to preserve numerical fidelity
        del trainer, model, base_model
        torch.cuda.empty_cache()

        print("Merging LoRA adapter in torch.float32...")
        fp32_base = WhisperForConditionalGeneration.from_pretrained(BASE_MODEL_ID, torch_dtype=torch.float32)
        peft_loaded = PeftModel.from_pretrained(fp32_base, str(lora_dir))
        merged = peft_loaded.merge_and_unload()

        merged_dir = args.output_dir / "merged_fp32"
        merged_dir.mkdir(parents=True, exist_ok=True)
        merged.save_pretrained(str(merged_dir))
        processor.save_pretrained(str(merged_dir))

        ct2_dir = args.output_dir / "woolly-whisper-ct2"
        convert_to_ctranslate2(merged_dir, ct2_dir)
        print(f"Done! Download '{ct2_dir}' into WoollyAI/models/stt/woolly-whisper-ct2 and update config.toml.")


if __name__ == "__main__":
    main()
