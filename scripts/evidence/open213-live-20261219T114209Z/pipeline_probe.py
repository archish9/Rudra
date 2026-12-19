"""OPEN-213 (b): the division reaches the live model profile.

Exercises Rudra's REAL startup pipeline against live Vaayu:
resolve_endpoint_hints -> safe_window_for -> resolve_advertised -> build_model,
then reads the coder model's profile max_input_tokens (the number deepagents'
0.85 trigger multiplies). Proves the derived window (advert/0.85, cold-clamped),
not the raw advert, is what the model runs with.
"""
import os
from rudra.config.loader import build_config
from rudra.llm.batching import resolve_endpoint_hints
from rudra.context.budget import safe_window_for, resolve_advertised, COLD_FIRST_REQUEST_TOKENS, SUMMARY_TRIGGER_FRACTION
from rudra.llm import build_model
from rudra.llm.providers import effective_base_url

BASE = "https://a.taila2bfc0.ts.net/v1"
toml = f"""
[model.default]
provider = "vaayu"
base_url = "{BASE}"
model = "vaayu"
[agent]
window_from_server = true
"""
p = "/tmp/open213_probe_proj"
os.makedirs(p + "/.rudra", exist_ok=True)
open(p + "/.rudra/config.toml", "w").write(toml)
cfg = build_config(project_root=p)

hints = resolve_endpoint_hints(cfg)
h = list(hints.values())[0]
advert = h.safe_window
derived = safe_window_for(h.max_seq_len, h.safe_window)
expected = min(advert, COLD_FIRST_REQUEST_TOKENS)
expected = int(expected / SUMMARY_TRIGGER_FRACTION)
if h.max_seq_len:
    expected = min(expected, h.max_seq_len)

adv_windows = {base: safe_window_for(hh.max_seq_len, hh.safe_window) for base, hh in hints.items()}
resolved = resolve_advertised(cfg, "coder", adv_windows, base_for=effective_base_url)
model = build_model("coder", cfg=cfg, advertised_window=resolved)
mit = (model.profile or {}).get("max_input_tokens")

print(f"live advert (safe_prefix_chain.tokens) = {advert}")
print(f"max_seq_len                            = {h.max_seq_len}")
print(f"safe_window_for -> derived window      = {derived}  (expected {expected})")
print(f"resolve_advertised -> threaded         = {resolved}")
print(f"coder model.profile.max_input_tokens   = {mit}")
print(f"trigger = 0.85 * max_input_tokens      = {round(SUMMARY_TRIGGER_FRACTION*mit)}")
print(f"raw-advert trigger (OLD code would be) = {round(SUMMARY_TRIGGER_FRACTION*advert)}")
print()
print("PASS(b):", mit == derived == expected and mit != advert and round(SUMMARY_TRIGGER_FRACTION*mit) == min(advert, COLD_FIRST_REQUEST_TOKENS) if advert else "no advert")
