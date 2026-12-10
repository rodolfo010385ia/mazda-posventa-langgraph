"""Configuración tipada del agente operativo Posventa mediante variables de entorno."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlparse

from pydantic import BeforeValidator, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from src.agent.control.contracts import DeliveryMode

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
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost"})
_REDACTED = "[REDACTED]"


def _parse_allowlist(value: object) -> object:
    """Admite listas JSON o valores separados por comas en el entorno."""
    if not isinstance(value, str):
        return value
    text = value.strip()
    if text.startswith("[") and text != _REDACTED:
        return json.loads(text)
    return tuple(item.strip() for item in text.split(",") if item.strip())


_Allowlist = Annotated[tuple[str, ...], NoDecode, BeforeValidator(_parse_allowlist)]


def _is_allowed_telegram_url(url: str) -> bool:
    if any(char.isspace() or ord(char) < 32 or char == "\\" for char in url):
        return False
    try:
        parsed = urlparse(url)
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or parsed.username is not None or "?" in url or "#" in url:
        return False
    if parsed.hostname in _LOCAL_HOSTS:
        return port != 0
    return (
        parsed.scheme == "https"
        and parsed.netloc.lower() == "api.telegram.org"
        and parsed.path in {"", "/"}
        and not parsed.params
    )


class AgentSettings(BaseSettings):
    """Parámetros de ejecución validados para entornos local DEV y contenedor Cloud Run."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        hide_input_in_errors=True,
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
    smtp_use_ssl: bool = Field(default=False)
    smtp_timeout_seconds: float = Field(default=15.0, gt=0.5, le=60.0)
    slack_alert_webhook_url: SecretStr | None = Field(default=None)

    # Panel local, laboratorio y Piloto Automático
    panel_host: str = Field(default="127.0.0.1")
    panel_port: int = Field(default=8765, ge=1, le=65535)
    panel_access_token: SecretStr | None = Field(default=None)
    panel_max_workers: int = Field(default=2, ge=1)
    panel_cases_dataset: Path = Field(default=Path("tests/suite/datasets/cases_9_matrix.json"))
    panel_guardrail_lab_enabled: bool = Field(default=False)
    panel_autopilot_interval_seconds: int = Field(default=300, ge=60, le=3600)
    panel_autopilot_max_cases_per_sweep: int = Field(default=3, ge=1, le=10)
    panel_autopilot_sim_auto_approve: bool = Field(default=False)

    # Entrega supervisada a destinos sintéticos o de prueba autorizados
    notify_delivery_mode: DeliveryMode = Field(default="sandbox")
    notify_test_email_to: str | None = Field(default=None, repr=False)
    notify_test_email_allowlist: _Allowlist = Field(default=(), repr=False)
    telegram_api_base_url: str = Field(default="https://api.telegram.org")
    telegram_bot_token: SecretStr | None = Field(default=None)
    telegram_chat_id: SecretStr | None = Field(default=None)
    telegram_allowed_chat_ids: _Allowlist = Field(default=(), repr=False)

    # Persistencia SQLite (configurable a /tmp/*.db en contenedores Cloud Run sin estado)
    agent_checkpoints_db: str = Field(default="data/checkpoints.db")
    agent_store_db: str = Field(default="data/long_term_store.db")
    agent_sandbox_checkpoints_db: str = Field(default="data/sandbox/checkpoints.db")
    agent_sandbox_store_db: str = Field(default="data/sandbox/long_term_store.db")
    agent_recursion_limit: int = Field(default=8, ge=3, le=15)

    # Umbral de escalamiento y política de pruebas de guardrails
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

    @model_validator(mode="after")
    def validate_notification_isolation(self) -> AgentSettings:
        """Restringe las opciones de laboratorio y los destinos de entrega de prueba."""
        if self.smtp_use_ssl and self.smtp_use_tls:
            raise ValueError("Aislamiento DEV: SMTP_USE_SSL y SMTP_USE_TLS son mutuamente excluyentes.")
        if self.env_name != "dev" and (
            self.notify_delivery_mode == "live_test"
            or self.panel_guardrail_lab_enabled
            or self.panel_autopilot_sim_auto_approve
        ):
            raise ValueError("Aislamiento DEV: live_test, el laboratorio y la auto-aprobación requieren ENV_NAME=dev.")
        if self.panel_host not in _LOCAL_HOSTS | {"0.0.0.0"}:
            raise ValueError("Aislamiento DEV: PANEL_HOST debe ser 127.0.0.1, localhost o 0.0.0.0.")
        if not _is_allowed_telegram_url(self.telegram_api_base_url):
            raise ValueError("Aislamiento DEV: TELEGRAM_API_BASE_URL debe usar https://api.telegram.org o un host local.")
        if self.notify_delivery_mode == "live_test":
            chat_id = self.telegram_chat_id.get_secret_value() if self.telegram_chat_id is not None else None
            for label, destination, allowlist in (
                ("NOTIFY_TEST_EMAIL_TO", self.notify_test_email_to, self.notify_test_email_allowlist),
                ("TELEGRAM_CHAT_ID", chat_id, self.telegram_allowed_chat_ids),
            ):
                if destination not in (None, "") and (destination == _REDACTED or destination not in allowlist):
                    raise ValueError(f"Aislamiento DEV: {label} debe pertenecer a su lista de destinos autorizados.")
        return self

    def ensure_sqlite_dirs(self) -> None:
        """Crea los directorios padre para las bases SQLite locales si no existen."""
        for raw_path in (
            self.agent_checkpoints_db,
            self.agent_store_db,
            self.agent_sandbox_checkpoints_db,
            self.agent_sandbox_store_db,
        ):
            if raw_path != ":memory:":
                Path(raw_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)


def get_settings() -> AgentSettings:
    """Construye y valida la configuración vigente."""
    settings = AgentSettings()
    settings.ensure_sqlite_dirs()
    return settings
