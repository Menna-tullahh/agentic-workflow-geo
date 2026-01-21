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
    es_index: str = Field(default="agentic_state_memory", alias="ES_INDEX")
    es_request_timeout_s: int = Field(default=60, alias="ES_REQUEST_TIMEOUT_S")
