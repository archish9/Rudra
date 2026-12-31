"""OPEN-281 probe: can laya 0.6.0 load and decide on this Linux box, through Rudra's own gate?

No Rudra source is changed. Builds the backend by hand with the loader the fix would use,
then runs Rudra's real triage gate over it.
"""

import json
import time
import traceback

import laya
from rudra.decide.backends import _AgentBackend
from rudra.decide.engine import DecisionEngine, should_act
from rudra.decide.gates import triage

REPO = "convaiinnovations/laya"
out = {"laya": laya.__version__}

# 1. The ONNX runtime's own loader, through laya.load: needs an exported graph.
try:
    laya.load(REPO, backend="onnx")
    out["onnx_load"] = "ok"
except Exception as e:
    out["onnx_load"] = f"{type(e).__name__}: {e}"

# 2. The torch loader.
t = time.perf_counter()
try:
    agent = laya.load(REPO)
    out["torch_load_s"] = round(time.perf_counter() - t, 2)
    out["torch_agent"] = repr(agent)
    out["device"] = str(getattr(agent, "device", None))
except Exception as e:
    out["torch_load"] = f"{type(e).__name__}: {e}"
    out["tb"] = traceback.format_exc()
    print(json.dumps(out, indent=2))
    raise SystemExit(1)

engine = DecisionEngine(_AgentBackend("onnx", agent, REPO))
tasks = [
    "Add a function add(a, b) to calc.py that returns a + b, with a pytest test.",
    "Fix the typo in README.md: 'recieve' -> 'receive'.",
    "Build a Flask REST API with SQLAlchemy models, auth, and migrations for a todo app.",
]
out["triage"] = []
for text in tasks:
    t = time.perf_counter()
    try:
        tri = triage(engine, text)
        secs = round(time.perf_counter() - t, 3)
        rec = {"task": text[:50], "seconds": secs, "triage": repr(tri)[:600]}
    except Exception as e:
        rec = {"task": text[:50], "error": f"{type(e).__name__}: {e}", "tb": traceback.format_exc()}
    out["triage"].append(rec)

# 3. The raw engine call, to read the Decision fields (usage, backend, acted).
t = time.perf_counter()
from rudra.decide.catalog import TASK_TRIAGE  # noqa: E402

ds = engine.decide({"task": tasks[0]}, TASK_TRIAGE)
out["engine_decide_s"] = round(time.perf_counter() - t, 3)
out["decisions"] = {
    qid: {
        "value": d.value,
        "confidence": round(d.confidence, 3),
        "abstain": d.abstain,
        "route": d.route,
        "backend": d.backend,
        "acts": should_act(d),
        "state_tokens": d.state_tokens,
        "state_tokens_dropped": d.state_tokens_dropped,
        "truncated": d.truncated,
    }
    for qid, d in ds.items()
}
print(json.dumps(out, indent=2, default=str))
