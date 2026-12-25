# Axiom — Evidence-backed decision-maker intelligence

A self-hosted, open-source-first **decision-maker intelligence platform** with a **clean domain + optional person lookup UI**, powered by Firecrawl JS rendering, SearXNG multi-source discovery, on-demand local **Qwen LLM**, Hunter/Mailmeteor-grade verification, and strict claim provenance.

---

## Clean Port Map

| Service | Port | Notes |
| --- | --- | --- |
| **Next.js Frontend UI** | `3000` | `http://localhost:3000` |
| **Firecrawl API (JS Crawler)** | `3002` | Self-hosted Docker container (falls back to `robots.txt`-compliant HTTP) |
| **PostgreSQL** | `5432` | Docker Compose only (local uses SQLite) |
| **Redis** | `6379` | Docker Compose only |
| **FastAPI Backend API** | `8000` | `http://127.0.0.1:8000/docs` |
| **SearXNG Search** | `8080` | Self-hosted Docker container (multi-source discovery) |
| **Local Qwen LLM (`llama-server`)** | `8090` | **On-demand** — auto-loads on lookup & auto-unloads after `180s` idle |

---

## Single Launcher (`START.bat`)

Run **one** script — no multiple popup CMD windows! Backend and Frontend run silently in the background with logs in `logs\`:

```cmd
START.bat
```

Useful commands:
- `START.bat status` — check status of Firecrawl (`3002`), SearXNG (`8080`), and Local LLM (`8090`)
- `START.bat stop` — cleanly stop Backend, Frontend, and Local LLM

---

## Local Qwen LLM Lifecycle (On-Demand + Idle Unload)

- Uses the pre-installed CUDA `llama-server.exe` runtime at `D:\ecogpt\runtimes\llama.cpp\llama-server.exe`.
- Loads **`D:\ecogpt\models\qwen2.5-7b-instruct-gguf\Qwen2.5-7B-Instruct-Q5_K_M.gguf`** (~5.4 GB Q5_K_M, hybrid GPU/RAM offload on RTX 4050 6 GB + 64 GB RAM with `8192` context) automatically on demand when extracting company/people intelligence.
- **Note about `D:\ecogpt\models\Qwen3.5-9B-Base`**: that folder holds ~18 GB bf16 multimodal base safetensors (not a quantized instruct GGUF), which cannot load fast inside 6 GB VRAM via `llama-server`. You can override `LLM_MODEL_PATH` in `.env` with any instruct GGUF at any time.
- **Automatic idle unload**: frees 100% of GPU VRAM and RAM automatically after `LLM_IDLE_UNLOAD_SECONDS=180` seconds (or immediately via **Unload LLM (Free VRAM)** in **Jobs & Health**).
- Every lookup transparently displays a badge: **`Local Qwen LLM`**, **`OpenRouter LLM`**, or **`Heuristic fallback`**.

---

## Honest Email Discovery & Pattern Experimentation

1. **Direct Discovery (`Discovered`)**
   - Extracts visible text emails, URL-decoded `mailto:` links, HTML entities, **Cloudflare `cfemail` XOR-obfuscated emails**, footers, `aria-label`, JSON-LD, `__NEXT_DATA__`, and public search snippets.
   - Prioritizes **owner / decision-maker** addresses first.
2. **Pattern Experimentation (`Inferred` — never labeled `Discovered`)**
   - `≥ 2` discovered personal samples → high-support pattern (`first.last@`, `first@`, `flast@`, etc., capped ≤ 62%).
   - `1` discovered personal sample → single-sample low-confidence hypothesis (capped ≤ 48%).
   - `0` personal samples + valid MX records → conservative unconfirmed hypothesis for top executives/decision-makers only (capped ≤ 38%, explicitly marked unconfirmed).
3. **Verification** (separate from discovery)
   - Syntax, DNS, MX + provider detection, disposable-domain check, role-address tagging, and optional conservative SMTP probing (`ENABLE_SMTP_PROBE=false` by default).

---

## Testing

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -v
```

---

## Docker Compose (Optional Full Stack)

```powershell
docker compose up --build -d
# Optional self-hosted Firecrawl:
docker compose --profile firecrawl up -d
```
