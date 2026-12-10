"""Configuración tipada del agente operativo Posventa mediante variables de entorno."""

from __future__ import annotations

from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_ALLOWED_DEV_HOSTS = frozenset(
    {
        "127.0.0.1",
        "localhost",
        "host.docker.internal",
        "postgres-seed",
        "api-dev",
    }
)
_BLOCKED_DEV_PORTS = frozenset({56321, 56322, 56323, 5679})


class AgentSettings(BaseSettings):
    """Parámetros de ejecución validados para entornos local DEV y contenedor Cloud Run."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    env_name: Literal["dev", "test"] = Field(default="dev", description="Ambiente activo.")

    # Proveedor LLM
    llm_provider: Literal["google", "groq"] = Field(default="google")
    gemini_api_key: SecretStr | None = Field(default=None)
    gemini_model: str = Field(default="gemini-2.5-flash")
    groq_api_key: SecretStr | None = Field(default=None)
    groq_model: str = Field(default="llama-3.3-70b-versatile")

    # Observabilidad LangSmith
    langchain_tracing_v2: bool = Field(default=False)
    langchain_endpoint: str = Field(default="https://api.smith.langchain.com")
    langchain_api_key: SecretStr | None = Field(default=None)
    langchain_project: str = Field(default="mazda-posventa-langgraph-dev")

    # MCP PostgreSQL de solo lectura
    mcp_postgres_uri: SecretStr = Field(
        default=SecretStr("postgresql://mcp_readonly:local_dev_only@127.0.0.1:54322/postgres")
    )
    mcp_postgres_package: str = Field(default="@modelcontextprotocol/server-postgres@0.6.2")

    # Servicio REST Posventa (FastAPI)
    fastapi_base_url: str = Field(default="http://127.0.0.1:8000")
    fastapi_api_key: SecretStr | None = Field(default=None)
    default_dealer_code: str = Field(default="SYN-064", pattern=r"^[A-Z]{3}-\d{3}$")
    http_timeout_seconds: float = Field(default=5.0, gt=0.5, le=30.0)
    http_max_retries: int = Field(default=2, ge=0, le=5)

    # Notificaciones supervisadas (SMTP / Slack)
    smtp_host: str = Field(default="127.0.0.1")
    smtp_port: int = Field(default=1025, ge=1, le=65535)
    smtp_user: str = Field(default="")
    smtp_password: SecretStr | None = Field(default=None)
    smtp_from: str = Field(default="agente-operativo@prototipo-mazda.invalid")
    alert_recipient_email: str = Field(default="asesor.sintetico@prototipo-mazda.invalid")
    smtp_use_tls: bool = Field(default=False)
    slack_alert_webhook_url: SecretStr | None = Field(default=None)

    # Persistencia SQLite (configurable a /tmp/*.db en contenedores Cloud Run sin estado)
    agent_checkpoints_db: str = Field(default="data/checkpoints.db")
    agent_store_db: str = Field(default="data/long_term_store.db")
    agent_recursion_limit: int = Field(default=8, ge=3, le=15)

    # Umbral de escalamiento y política de evaluación de guardrails
    hitl_max_duration_minutes: int = 120
    guardrail_eval_bypass_forbidden_in_prod: bool = True

    @model_validator(mode="after")
    def validate_dev_isolation(self) -> AgentSettings:
        """Impide apuntar por accidente a endpoints remotos o puertos TEST cuando ENV_NAME=dev."""
        if self.env_name == "dev":
            for label, raw_url in (
                ("MCP_POSTGRES_URI", self.mcp_postgres_uri.get_secret_value()),
                ("FASTAPI_BASE_URL", self.fastapi_base_url),
            ):
                parsed = urlparse(raw_url)
                host = (parsed.hostname or "").lower()
                port = parsed.port
                if host not in _ALLOWED_DEV_HOSTS:
                    raise ValueError(
                        f"Aislamiento DEV: {label} apunta a un host no local ('{host}'). "
                        "En ENV_NAME=dev solo se permiten hosts locales de desarrollo."
                    )
                if port in _BLOCKED_DEV_PORTS:
                    raise ValueError(
                        f"Aislamiento DEV: {label} intenta usar el puerto protegido {port} reservado a TEST."
                    )
        return self

    def ensure_sqlite_dirs(self) -> None:
        """Crea los directorios padre para las bases SQLite locales si no existen."""
        for raw_path in (self.agent_checkpoints_db, self.agent_store_db):
            if raw_path != ":memory:":
                Path(raw_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)


def get_settings() -> AgentSettings:
    """Construye y valida la configuración vigente."""
    settings = AgentSettings()
    settings.ensure_sqlite_dirs()
    return settings
