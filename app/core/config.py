# app/core/config.py
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
# from dotenv import load_dotenv

class Settings(BaseSettings):
    # load_dotenv()

    model_config = SettingsConfigDict(
        env_prefix="",
        extra="ignore",
        env_file=".env",
        env_file_encoding="utf-8",
    )
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    # File logging
    log_to_file: bool = Field(default=True, alias="LOG_TO_FILE")
    log_file_path: str = Field(default="logs/app.log", alias="LOG_FILE_PATH")
    log_max_bytes: int = Field(default=10_000_000, alias="LOG_MAX_BYTES")  # ~10MB
    log_backup_count: int = Field(default=5, alias="LOG_BACKUP_COUNT")

    # Audit sink
    audit_to_file: bool = Field(default=True, alias="AUDIT_TO_FILE")
    audit_file_path: str = Field(default="logs/audit.jsonl", alias="AUDIT_FILE_PATH")

    # OpenAI
    # openai_api_key: str | None = Field(default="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", alias="OPENAI_API_KEY")
    openai_api_key: str | None = Field(default=None, alias="OPENAI_API_KEY")

    openai_model: str = Field(default="gpt-4o-mini", alias="OPENAI_MODEL")
    openai_prefer_responses_parse: bool = Field(default=True, alias="OPENAI_PREFER_RESPONSES_PARSE")

    # OpenAI Speech-to-Text (voice input)
    openai_stt_model: str = Field(default="gpt-4o-mini-transcribe", alias="OPENAI_STT_MODEL")


    helpcenter_docs_dir: str = Field(default="data/help_center", alias="HELPCENTER_DOCS_DIR")
    rag_index_path: str = Field(default="data/rag/index.pkl", alias="RAG_INDEX_PATH")
    rag_embedding_model: str = Field(default="text-embedding-3-small", alias="RAG_EMBEDDING_MODEL")
    rag_chunk_chars: int = Field(default=1200, alias="RAG_CHUNK_CHARS")
    rag_chunk_overlap: int = Field(default=150, alias="RAG_CHUNK_OVERLAP")
    rag_top_k: int = Field(default=6, alias="RAG_TOP_K")
    rag_min_similarity: float = Field(default=0.20, alias="RAG_MIN_SIMILARITY")

    # State memory backend
    memory_backend: str = Field(default="in_memory", alias="MEMORY_BACKEND")
    # Elasticsearch connection (used when MEMORY_BACKEND=elasticsearch)
    es_url: str = Field(default="http://localhost:9200", alias="ES_URL")
    es_username: str | None = Field(default=None, alias="ES_USERNAME")
    es_password: str | None = Field(default=None, alias="ES_PASSWORD")

    es_api_key: str | None = Field(default=None, alias="ES_API_KEY")
    es_index: str = Field(default="agentic_wizard_memory", alias="ES_INDEX")
    es_request_timeout_s: int = Field(default=60, alias="ES_REQUEST_TIMEOUT_S")
    
    # Authentication / JWT
    auth_enabled: bool = Field(default=False, alias="AUTH_ENABLED")

    # Optional: bearer token can be an "encrypted wrapper" around the real JWT.
    # If token starts with TOKEN_PRE_ENCRYPTION_KEY and ends with TOKEN_POST_ENCRYPTION_KEY,
    # we strip the wrappers and Base64-decode the middle to recover the underlying JWT.
    # If the wrappers are not present, the token is treated as a normal JWT.
    token_pre_encryption_key: str = Field(default="", alias="TOKEN_PRE_ENCRYPTION_KEY")
    token_post_encryption_key: str = Field(default="", alias="TOKEN_POST_ENCRYPTION_KEY")

    # Supported algorithms typically: HS512 (shared secret) or RS256 (public key verify)
    jwt_algorithm: str = Field(default="HS512", alias="JWT_ALGORITHM")
    jwt_secret: str | None = Field(default=None, alias="JWT_SECRET")
    jwt_public_key: str | None = Field(default=None, alias="JWT_PUBLIC_KEY")

    jwt_issuer: str | None = Field(default=None, alias="JWT_ISSUER")
    jwt_audience: str | None = Field(default=None, alias="JWT_AUDIENCE")
    jwt_leeway_seconds: int = Field(default=0, alias="JWT_LEEWAY_SECONDS")

    jwt_enforce_request_match: bool = Field(default=True, alias="JWT_ENFORCE_REQUEST_MATCH")

    # Browser clients on another origin (the web app). Comma-separated, e.g. "http://localhost:4200".
    # Empty = no CORS headers. WebSockets are not subject to CORS.
    cors_allow_origins: str = Field(default="", alias="CORS_ALLOW_ORIGINS")

    workplan_api_base_url: str = Field(
    default="https://109.205.182.70:8760",
    alias="WORKPLAN_API_BASE_URL",
    )

    workplan_offices_path: str = Field(
        default="/employer/api/v1/office",
        alias="WORKPLAN_OFFICES_PATH",
    )

    # Office fuzzy matching
    # - 1.0 means exact match
    office_match_min_ratio: float = Field(
        default=0.80,
        alias="OFFICE_MATCH_MIN_RATIO",
    )

    employee_api_base_url: str = Field(
        default="https://stagingdev.geointime.com",
        alias="EMPLOYEE_API_BASE_URL",
    )
    shift_api_base_url: str = Field(
        default="https://stagingdev.geointime.com",
        alias="SHIFT_API_BASE_URL",
    )

    # Tasks analyzer
    tasks_stale_default_days: int = Field(default=14, alias="TASKS_STALE_DEFAULT_DAYS")
    tasks_week_start: str = Field(default="sunday", alias="TASKS_WEEK_START")  # sunday|monday|saturday
    tasks_due_soon_hours: int = Field(default=48, alias="TASKS_DUE_SOON_HOURS")
    tasks_analyzer_understand_model: str | None = Field(default=None, alias="TASKS_ANALYZER_UNDERSTAND_MODEL")  # None → openai_model
    tasks_analyzer_answer_model: str | None = Field(default=None, alias="TASKS_ANALYZER_ANSWER_MODEL")          # used in P08
    tasks_entity_match_min_score: float = Field(default=0.72, alias="TASKS_ENTITY_MATCH_MIN_SCORE")  # same default as best_name_match
    tasks_max_site_calls: int = Field(default=30, alias="TASKS_MAX_SITE_CALLS")  # also used by P06
    tasks_use_aggregates: bool = Field(default=True, alias="TASKS_USE_AGGREGATES")  # R3 on/off
    tasks_use_employee_stats: bool = Field(default=False, alias="TASKS_USE_EMPLOYEE_STATS")  # R4 (unverified for USER tokens)
    tasks_max_enrich: int = Field(default=150, alias="TASKS_MAX_ENRICH")
    tasks_max_rows: int = Field(default=5000, alias="TASKS_MAX_ROWS")
    tasks_concurrency: int = Field(default=8, alias="TASKS_CONCURRENCY")
    tasks_time_budget_s: float = Field(default=10.0, alias="TASKS_TIME_BUDGET_S")
    tasks_analyzer_debug: bool = Field(default=False, alias="TASKS_ANALYZER_DEBUG")  # adds data.debug to the result
    tasks_analyzer_debug_prompts: bool = Field(default=False, alias="TASKS_ANALYZER_DEBUG_PROMPTS")  # + the full understanding system prompt (also turns the debug view on)

    # Analytics history + PDF export (app/reporting, P14)
    analytics_history_limit: int = Field(default=10, alias="ANALYTICS_HISTORY_LIMIT")  # answers kept per conversation; 0 = off
    analytics_history_max_rows: int = Field(default=50, alias="ANALYTICS_HISTORY_MAX_ROWS")  # table rows kept per result
    export_ttl_hours: int = Field(default=24, alias="EXPORT_TTL_HOURS")
    export_backend: str | None = Field(default=None, alias="EXPORT_BACKEND")  # in_memory|elasticsearch; None → MEMORY_BACKEND
    export_es_index: str = Field(default="agentic_analytics_exports", alias="EXPORT_ES_INDEX")
    export_max_pdf_pages: int = Field(default=60, alias="EXPORT_MAX_PDF_PAGES")
    export_check_owner: bool = Field(default=False, alias="EXPORT_CHECK_OWNER")  # off for now: any valid caller with the id can download

    # Task Management API (read-only client)
    taskmgmt_api_base_url: str = Field(default="https://stagingdev.geointime.com/taskmgmt", alias="TASKMGMT_API_BASE_URL")
    taskmgmt_page_size: int = Field(default=1000, alias="TASKMGMT_PAGE_SIZE")
    taskmgmt_timeout_s: float = Field(default=10.0, alias="TASKMGMT_TIMEOUT_S")
    taskmgmt_list_timeout_s: float = Field(default=20.0, alias="TASKMGMT_LIST_TIMEOUT_S")
