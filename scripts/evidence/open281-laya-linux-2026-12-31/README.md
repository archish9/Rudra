# OPEN-281 — laya on Linux, probe of 2026-12-31

Machine: Linux 6.17, Python 3.12.3, laya 0.6.0, torch 2.16.0+cu132, onnxruntime 1.29.0
(CPU provider only), NVIDIA RTX 5060 Ti 16 GB. Rudra `a408ae1`, no source changed.

`probe.py` builds Rudra's `_AgentBackend` by hand around the loader the fix uses and runs
Rudra's real `triage` gate over it. Run from the repo root:

    PATH="$PWD/.venv/bin:$PATH" .venv/bin/python scripts/evidence/open281-laya-linux-2026-12-31/probe.py

What it showed (`probe-output.json`, `probe-stderr.txt`):

- `laya.load(repo, backend="onnx")` → `FileNotFoundError: ONNX model not found at
  'laya.onnx'. Please run export_onnx.py first.` The Hub repo `convaiinnovations/laya` at
  `ed6524f5ce8961e6b8dbd25004fa9b8ac8e80ec5` ships `model.safetensors` and no `.onnx` file,
  and the laya 0.6.0 wheel ships no exporter.
- `laya.load(repo)` → `Agent(model_id='convaiinnovations/laya', device=cuda)`, 75.7 s
  including the 843 MB first download.
- Rudra's `triage` gate decided all three tasks through it; the engine's decisions acted
  (`needs_tests` 0.808, `domain` python 0.996) and carried laya's `usage`
  (`state_tokens` 31).
- stderr: laya clamps one checkpoint temperature (`choice:11+`) and says so with a
  `RuntimeWarning`; huggingface_hub prints a `Fetching 5 files` progress bar on every load,
  cached or not (left out of `probe-stderr.txt`).

Measured separately the same day, checkpoint cached: load 2.66 s on cuda (including the
torch import), 0.40 s on cpu; first `laya.decide` 0.29 s cuda, 0.47 s cpu;
`torch.cuda.memory_allocated()` 1,607 MiB with the cuda agent loaded.
