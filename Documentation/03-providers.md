# 3. Choosing a Model

Rudra talks to five kinds of backend. Pick one, copy the block, run `rudra models test`.

- [Which should I use?](#which-should-i-use)
- [What a model must be able to do](#what-a-model-must-be-able-to-do)
- [Ollama — local](#ollama--local)
- [OpenAI-compatible — OpenRouter, vLLM, LM Studio, Groq, Together, NVIDIA](#openai-compatible--openrouter-vllm-lm-studio-groq-together-nvidia)
- [Anthropic](#anthropic)
- [OpenAI](#openai)
- [Google](#google)
- [Switching between them](#switching-between-them)

---

## Which should I use?

| You want | Use | Notes |
|---|---|---|
| Everything on my own machine, no bills | **Ollama** | Needs a capable GPU or lots of RAM |
| To try Rudra on a laptop right now | **OpenAI-compatible** → OpenRouter | Free models available; sign-up required |
| The strongest coding models | **Anthropic** or **OpenAI** | Paid, and your code goes to their servers |
| A model I'm already self-hosting | **OpenAI-compatible** → your vLLM endpoint | One `base_url` change |
| Gemini | **Google** | Paid |

Not sure? Start with **OpenRouter** — no hardware needed and free models to test with. Move to Ollama once you know Rudra suits you.

---

## What a model must be able to do

Two hard requirements:

**1. Tool calling.** Rudra works by calling tools — reading files, writing files, updating the plan. A model that can't call tools can't drive Rudra at all, no matter how well it writes code. `rudra models test` checks this explicitly in its **Tools** column.

**2. At least 32B parameters.** Rudra used to carry workarounds for small models — blocking tools they misused, re-injecting instructions they forgot. Those were removed. Smaller models will produce broken plans and half-written files. 7B and 14B models are not supported.

---

## Ollama — local

Everything stays on your machine. No key, no bill, no network.

**Setup**

```bash
# 1. Install from https://ollama.com/download
# 2. Start the server (own terminal, leave running)
ollama serve

# 3. Pull a model
ollama pull qwen3:32b

# 4. Confirm
ollama list
```

**`.rudra/config.toml`**

```toml
[model.default]
provider = "ollama"
base_url = "http://localhost:11434"
model = "qwen3:32b"
context_tokens = 32768
```

**Two things people get wrong here**

*Set `RUDRA_CONTEXT_TOKENS`.* Ollama allocates a **4096-token** window by default and silently truncates past it — no error, just a confused agent that forgets its own plan. Setting this raises the allocation to match your model.

*Model names contain colons, and that's fine.* `qwen3:32b` is one name; the `:32b` is a tag, not a separator. Rudra handles it.

**Good choices**

| Model | Size | Best at |
|---|---|---|
| `qwen3:32b` | ~20GB | General planning and coding |
| `qwen3-coder:32b` | ~20GB | Writing code specifically |

A nice combination — reason with one, write with the other:

```toml

[model.planner]
model = "qwen3:32b"

[model.coder]
model = "qwen3-coder:32b"
```

**Remote Ollama**

Running Ollama on another machine? Just change the URL:

```toml
[model.default]
base_url = "http://192.168.1.50:11434"
```

---

## OpenAI-compatible — OpenRouter, vLLM, LM Studio, Groq, Together, NVIDIA

One provider covers every service speaking the OpenAI chat API. Only `base_url` and the model name change.

### OpenRouter

Hundreds of models behind one key, including free ones. Get a key at [openrouter.ai](https://openrouter.ai).

```toml
# .rudra/config.toml
[model.default]
provider = "openai_compatible"
base_url = "https://openrouter.ai/api/v1"
model = "nvidia/nemotron-3-ultra-550b-a55b:free"
api_key_env = "OPENROUTER_API_KEY"
context_tokens = 131072
```

```bash
# .env  (gitignored — the key itself never goes in config.toml)
OPENROUTER_API_KEY=sk-or-v1-your-key-here
```

> **About the free tier.** Models ending in `:free` are genuinely free but heavily shared. Expect two failure modes: `429 Rate limit exceeded: free-models-per-day` when your daily allowance runs out, and `502 ResourceExhausted` when the upstream provider is momentarily saturated. The 502 usually clears on a retry; the 429 doesn't. Adding a small credit balance lifts the daily cap. Fine for trying Rudra out — for real work, use a paid model.

### vLLM (self-hosted)

```toml
# .rudra/config.toml
[model.default]
provider = "openai_compatible"
base_url = "http://localhost:8000/v1"
model = "Qwen/Qwen3-32B"
api_key_env = "VLLM_API_KEY"
context_tokens = 32768
```

```bash
# .env  (gitignored — the key itself never goes in config.toml)
VLLM_API_KEY=not-used-but-required
```

Rudra needs a key for every `openai_compatible` server, even one that doesn't check it, so give it any non-empty value. vLLM checks the key only if the server was started with `--api-key`, or with `VLLM_API_KEY` set where the server runs. In that case, set `VLLM_API_KEY` above to the server's key.

**vLLM 0.32.0 or later is recommended.** Older versions refuse a request outright when the prompt plus Rudra's reply limit would not fit in the server's context window, which can stop a run partway through. From 0.32.0, vLLM lowers the reply limit to fit instead. To see which version a server runs: `curl http://localhost:8000/version`.

### LM Studio

Start the local server from LM Studio's Developer tab:

```toml
# .rudra/config.toml
[model.default]
provider = "openai_compatible"
base_url = "http://localhost:1234/v1"
model = "qwen3-32b"
api_key_env = "LMSTUDIO_API_KEY"
```

```bash
# .env  (gitignored — the key itself never goes in config.toml)
LMSTUDIO_API_KEY=lm-studio
```

### Groq

```toml
# .rudra/config.toml
[model.default]
provider = "openai_compatible"
base_url = "https://api.groq.com/openai/v1"
model = "llama-3.3-70b-versatile"
api_key_env = "GROQ_API_KEY"
```

```bash
# .env  (gitignored — the key itself never goes in config.toml)
GROQ_API_KEY=gsk_...
```

### Together

```toml
# .rudra/config.toml
[model.default]
provider = "openai_compatible"
base_url = "https://api.together.xyz/v1"
model = "Qwen/Qwen3-32B-Instruct"
api_key_env = "TOGETHER_API_KEY"
```

```bash
# .env  (gitignored — the key itself never goes in config.toml)
TOGETHER_API_KEY=...
```

### NVIDIA NIM

```toml
# .rudra/config.toml
[model.default]
provider = "openai_compatible"
base_url = "https://integrate.api.nvidia.com/v1"
model = "nvidia/nemotron-3-ultra-550b-a55b"
api_key_env = "NVIDIA_API_KEY"
temperature = 1.0
max_output_tokens = 16384
```

```bash
# .env  (gitignored — the key itself never goes in config.toml)
NVIDIA_API_KEY=nvapi-...
```

> **Reasoning mode is not enabled.** NVIDIA's own examples switch it on with an
> `extra_body` payload — `{"chat_template_kwargs": {"enable_thinking": true},
> "reasoning_budget": 16384}` — and Rudra has no configuration key for arbitrary
> request-body extras, so the model answers without its thinking pass. Nothing
> breaks; you get a capable non-reasoning model. The same gap means `top_p` is
> not configurable either.

> **Use `openai_compatible`, not `openai`, for all of these** — even though they speak OpenAI's API. The `openai` provider enables OpenAI's Responses API, which these servers don't implement. `openai_compatible` deliberately turns it off.

---

## Vaayu — the main local-first target

Vaayu is Rudra's primary target (a local-first coding engine). It speaks the
OpenAI wire protocol, so it has its own `provider = "vaayu"` entry rather than
reusing `openai_compatible`:

```toml
# .rudra/config.toml
[model.default]
provider = "vaayu"
base_url = "https://your-vaayu-host/v1"   # default if omitted: http://localhost:8000/v1
model = "vaayu"
context_tokens = 16384                     # match the server's max_seq_len

[model.planner]
provider = "vaayu"
base_url = "https://your-vaayu-host/v1"
model = "vaayu"
context_tokens = 16384

[model.coder]
provider = "vaayu"
base_url = "https://your-vaayu-host/v1"
model = "vaayu"
context_tokens = 16384
```

No API key is needed — Vaayu runs locally and the provider supplies a placeholder
that `ChatOpenAI` is happy with. Check reachability with `rudra models test`
before a run; it must show **`Reach: ok`** and **`Tools: ok`**.

What is Vaayu-specific and already handled for you:

- **`session_id` is required.** Vaayu rejects a session-less request with
  `HTTP 400` (`REQUIRE_SESSION_ID`) — it keys its cross-turn prefix cache on the
  session. Rudra sends `session_id` automatically in the request body for every
  agent call, so you do not set anything.
- **Tool calling is parsed server-side.** Vaayu returns standard OpenAI
  `tool_calls`; Rudra needs no provider-specific handling. (Models served through
  Vaayu — e.g. MiniMax, Qwen — emit their own native tool-call syntax, which
  Vaayu translates.)
- **Batching hint.** Rudra reads the server's recommended client concurrency from
  `GET /v1/models`. A streamed-MoE server typically advertises serial
  (`recommended_client_concurrency: 1`), so the worktree-parallel fan-out stays
  off and the run is one-at-a-time; that is expected, not a misconfiguration.

> **Streamed tool calls and wrapper-less models.** Rudra runs with `--stream`.
> A model whose native tool call has a wrapper marker (MiniMax, Qwen) streams
> cleanly. A model that emits a bare JSON object with *no* marker (e.g. Llama-3.x)
> cannot be buffered mid-stream, so its tool call can leak into the message
> content when streamed. If you ever point a role at such a model, run that role
> non-streamed. This does not affect MiniMax or Qwen.

---

## Anthropic

```toml
# .rudra/config.toml
[model.default]
provider = "anthropic"
model = "claude-sonnet-4-5-20250929"
api_key_env = "ANTHROPIC_API_KEY"
```

```bash
# .env  (gitignored — the key itself never goes in config.toml)
ANTHROPIC_API_KEY=sk-ant-...
```

No `base_url` needed. Anthropic reports its own context window, so `RUDRA_CONTEXT_TOKENS` is optional — set it only to deliberately use less.

---

## OpenAI

```toml
# .rudra/config.toml
[model.default]
provider = "openai"
model = "gpt-5.4"
api_key_env = "OPENAI_API_KEY"
```

```bash
# .env  (gitignored — the key itself never goes in config.toml)
OPENAI_API_KEY=sk-...
```

Use this only for OpenAI's own API. Anything else that merely speaks the same protocol wants `openai_compatible`.

---

## Google

```toml
# .rudra/config.toml
[model.default]
provider = "google"
model = "gemini-2.5-pro"
api_key_env = "GOOGLE_API_KEY"
```

```bash
# .env  (gitignored — the key itself never goes in config.toml)
GOOGLE_API_KEY=...
```

---

## Switching between them

Editing `.rudra/config.toml` is the usual way. For a one-off, override on the command line:

```bash
RUDRA_PROVIDER=ollama RUDRA_MODEL=qwen3:32b rudra "write a parser"
```

Environment variables beat both config files, so this works without touching either.

To see which layer a setting actually came from:

```bash
rudra config list
```

After any change:

```bash
rudra models test
```

If the table shows all `ok`, you're set. If not, [Troubleshooting](06-troubleshooting.md) decodes the message.

The table's **Latency** column is one tool-call round trip against each
endpoint. It is worth reading before you settle on a provider: a run's
duration is calls × latency, the coder makes the majority of the calls, and
`[model.coder]` need not name the same model as the rest. See
[Configuration → Which role to change
first](02-configuration.md#which-role-to-change-first).

---

**Next:** [CLI Reference](04-cli-reference.md) · [Configuration](02-configuration.md)
