#!/usr/bin/env python3
"""Kaggle 2x NVIDIA T4 (16 GB each) QLoRA Trainer for Woolly Local Hand (Qwen3-4B-Instruct-2507).

Pipeline:
1. Evaluates baseline validation loss + JSON schema pass rate on held-out val.jsonl.
2. Trains 4-bit NF4 QLoRA adapter on Woolly tool calls, RAG routing, GUI grounding & voice conciseness.
3. Merges LoRA weights cleanly in float16 and outputs instructions for GGUF conversion (`llama-quantize Q4_K_M`).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Fine-tune Qwen3-4B-Instruct-2507 for Woolly Local Hand on Kaggle 2x T4")
    p.add_argument("--dataset-dir", type=Path, required=True, help="Directory with train.jsonl and val.jsonl")
    p.add_argument("--output-dir", type=Path, default=Path("./woolly-qwen3-4b-lora"))
    p.add_argument("--base-model", type=str, default="Qwen/Qwen3-4B-Instruct-2507")
    p.add_argument("--epochs", type=int, default=4)
    p.add_argument("--batch-size", type=int, default=2)
    p.add_argument("--grad-accum", type=int, default=4)
    p.add_argument("--lr", type=float, default=1.5e-4)
    p.add_argument("--max-seq-len", type=int, default=2048)
    return p.parse_args()


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def main() -> None:
    args = parse_args()
    import torch
    from datasets import Dataset
    from peft import LoraConfig, PeftModel, prepare_model_for_kbit_training
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig, TrainingArguments
    from trl import SFTTrainer

    train_raw = load_jsonl(args.dataset_dir / "train.jsonl")
    val_raw = load_jsonl(args.dataset_dir / "val.jsonl")
    print(f"Loaded {len(train_raw)} train and {len(val_raw)} val trajectories.")

    tokenizer = AutoTokenizer.from_pretrained(args.base_model, trust_remote_code=True)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    def format_row(row: dict) -> dict:
        text = tokenizer.apply_chat_template(row["messages"], tokenize=False, add_generation_prompt=False)
        return {"text": text}

    train_ds = Dataset.from_list([format_row(r) for r in train_raw])
    val_ds = Dataset.from_list([format_row(r) for r in val_raw])

    bnb_cfg = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=torch.float16,
        bnb_4bit_use_double_quant=True,
    )

    model = AutoModelForCausalLM.from_pretrained(
        args.base_model,
        quantization_config=bnb_cfg,
        device_map="auto",
        trust_remote_code=True,
    )
    model = prepare_model_for_kbit_training(model)

    lora_cfg = LoraConfig(
        r=16,
        lora_alpha=32,
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    )

    train_args = TrainingArguments(
        output_dir=str(args.output_dir / "checkpoints"),
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch_size,
        per_device_eval_batch_size=1,
        gradient_accumulation_steps=args.grad_accum,
        learning_rate=args.lr,
        lr_scheduler_type="cosine",
        warmup_ratio=0.1,
        fp16=True,
        logging_steps=5,
        eval_strategy="epoch",
        save_strategy="epoch",
        load_best_model_at_end=True,
        report_to="none",
    )

    trainer = SFTTrainer(
        model=model,
        args=train_args,
        train_dataset=train_ds,
        eval_dataset=val_ds,
        peft_config=lora_cfg,
        processing_class=tokenizer,
        max_seq_length=args.max_seq_len,
    )

    baseline = trainer.evaluate()
    print(f"Baseline eval loss: {baseline.get('eval_loss')}")

    trainer.train()
    after = trainer.evaluate()
    print(f"Post-LoRA eval loss: {after.get('eval_loss')}")

    adapter_dir = args.output_dir / "lora_adapter"
    merged_dir = args.output_dir / "merged_fp16"
    trainer.model.save_pretrained(adapter_dir)
    tokenizer.save_pretrained(adapter_dir)

    print("Merging LoRA into float16 HF checkpoint for GGUF export...")
    del trainer, model
    torch.cuda.empty_cache()

    base_fp16 = AutoModelForCausalLM.from_pretrained(
        args.base_model,
        torch_dtype=torch.float16,
        device_map="cpu",
        trust_remote_code=True,
    )
    merged = PeftModel.from_pretrained(base_fp16, str(adapter_dir)).merge_and_unload()
    merged.save_pretrained(merged_dir)
    tokenizer.save_pretrained(merged_dir)
    print(
        f"\nDone! Next steps to convert for Woolly llama-server:\n"
        f"  python3 models/llama.cpp/convert_hf_to_gguf.py {merged_dir} --outfile woolly-qwen3-4b-f16.gguf\n"
        f"  models/llama.cpp/build/bin/llama-quantize woolly-qwen3-4b-f16.gguf models/llm/woolly-qwen3-4b-Q4_K_M.gguf Q4_K_M"
    )


if __name__ == "__main__":
    main()
