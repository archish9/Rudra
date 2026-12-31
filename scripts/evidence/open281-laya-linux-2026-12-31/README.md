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

## Live run, after the fix (2026-12-31, commit `26803f9`)

A real `rudra --auto --allow-shell` run on this Linux machine against local
Vaayu (`provider = "vaayu"`, `http://127.0.0.1:9999/v1`), on the tempconv seed
(`scripts/baseline_project/REQUEST.txt`), in a scratch project configured the
user's way (its own `.rudra/config.toml`, no `.env`, `[decide]` at defaults).
Archive: `~/.local/state/rudra/runs/open281-live-run0-f1722073/62a719ca7fe7/`.

- `live-doctor-rows.txt`: `rudra doctor` on that project before the run, exit 0.
- `live-run-laya-records.jsonl`: every `decide_load`, `decision` and
  `decide_fit` record from the run's debug log, plus its `run` and
  `empty-attempt` NOTICEs. There was no `decide-load` NOTICE.

What it shows:

- laya loaded at setup: `decide_load` torch, `convaiinnovations/laya`, cuda,
  2.341 s, ok.
- 6 `decision` records, one triage (3 questions) per task, `backend: torch`,
  `state_tokens` 19 and 14, nothing truncated. One acted: t1's `domain` =
  python (0.8792). t2's `needs_tests` (0.7656, not abstaining) shows
  `acted: false` because the gate acts only to SKIP tests, below 0.25
  (`decide/gates.py:192-201`).
- At run end auto-fit loaded laya again (1.142 s, ok) and ran the torch fit
  (`decide_fit` backend torch: `complexity` 33 rows, `domain` 29, both
  declined as too few; `needs_tests` has no label). No `auto-fit skipped`
  warning, so OPEN-283's fix held live.
- The run exited 1 (t1 done, t2 BLOCKED by two empty attempts), over a project
  whose gate passed all 5 stages and whose 3 tests pass. laya changed nothing
  for t2. Filed as OPEN-285.
- Wall time 3,087 s; planner 2,005 s of it (9 calls).
