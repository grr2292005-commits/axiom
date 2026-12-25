from pathlib import Path
from typing import List
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Database
    database_url: str = "sqlite:///./data/dmie.db"

    # Queue ("background" for local zero-infra dev, "celery" for Redis+Celery)
    queue_mode: str = "background"
    redis_url: str = "redis://localhost:6379/0"

    # Crawling
    firecrawl_url: str = ""
    firecrawl_api_key: str = ""
    crawl_max_pages_per_domain: int = 8
    crawl_request_delay_seconds: float = 0.6
    crawl_timeout_seconds: int = 15
    crawl_respect_robots: bool = True
    crawl_user_agent: str = "AxiomBot/1.0 (+self-hosted evidence-backed research tool)"

    # Search
    searxng_url: str = ""
    serper_api_key: str = ""
    search_max_results: int = 8
    search_cache_ttl_hours: int = 24
    cache_ttl_hours: int = 24

    # Public GitHub Enrichment (optional token lifts rate limit 60 -> 5000 req/hr)
    github_enrich_enabled: bool = True
    github_token: str = ""
    github_max_members: int = 6

    # Local LLM (OpenAI-compatible: managed llama-server on port 8090, Ollama, vLLM)
    llm_enabled: bool = True
    llm_auto_manage: bool = True
    llm_server_bin: str = r"D:\ecogpt\runtimes\llama.cpp\llama-server.exe"
    llm_model_path: str = r"D:\ecogpt\models\qwen2.5-7b-instruct-gguf\Qwen2.5-7B-Instruct-Q5_K_M.gguf"
    llm_base_url: str = "http://127.0.0.1:8090/v1"
    llm_api_key: str = "local-no-key"
    llm_model: str = "qwen2.5-7b-instruct"
    llm_context_size: int = 8192
    llm_gpu_layers: int = 20
    llm_idle_unload_seconds: int = 180
    llm_timeout_seconds: int = 90
    openrouter_api_key: str = ""
    openrouter_model: str = "qwen/qwen-2.5-7b-instruct"

    # Email Verification
    enable_smtp_probe: bool = True
    smtp_timeout_seconds: int = 4
    smtp_from_address: str = "verify@axiom.local"
    smtp_delay_seconds: float = 0.6
    dns_timeout_seconds: int = 5

    # Optional External Verifier: Pingutil (smart fallback when local SMTP is blocked/unavailable)
    pingutil_api_key: str = ""
    pingutil_base_url: str = "https://pingutil.com/v1/verify"
    pingutil_always_use: bool = False
    pingutil_timeout_seconds: int = 10

    # Pattern Inference (evidence-backed only: >= 1 discovered personal sample by default)
    pattern_min_support: int = 2
    allow_single_sample_inference: bool = True
    allow_unconfirmed_dm_inference: bool = False

    # API
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    @property
    def cors_origin_list(self) -> List[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def ensure_data_dir(self) -> None:
        if self.database_url.startswith("sqlite:///"):
            raw = self.database_url.replace("sqlite:///", "", 1)
            db_path = Path(raw)
            if not db_path.is_absolute():
                db_path = Path.cwd() / db_path
            db_path.parent.mkdir(parents=True, exist_ok=True)


settings = Settings()
