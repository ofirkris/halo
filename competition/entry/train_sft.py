"""Runs Halo's stock SFT script with a hard cap on this process's GPU memory, for a shared GPU.
Usage (repository root, stock Halo image): DESK_MEM_GB=60 python competition/entry/train_sft.py <config.yaml> [overrides]
Without DESK_MEM_GB it is exactly `python scripts/training/sft.py ...`."""
import os
import runpy
import sys

cap = float(os.environ.get("DESK_MEM_GB", "0"))
if cap:
    import torch
    torch.cuda.set_per_process_memory_fraction(min(1.0, cap * 2 ** 30 / torch.cuda.get_device_properties(0).total_memory))
    print(f"GPU memory capped at {cap} GB for this process", flush=True)
sys.argv = ["scripts/training/sft.py"] + sys.argv[1:]
runpy.run_path("scripts/training/sft.py", run_name="__main__")
