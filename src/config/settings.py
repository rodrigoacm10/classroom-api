from typing import Literal
from urllib.parse import quote, urlsplit

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Locus"
    app_version: str = "0.2.0"
    database_url: str = "postgresql+psycopg://classroom:classroom@localhost:5432/classroom"

    @field_validator("database_url", mode="before")
    @classmethod
    def assemble_db_connection(cls, v: str) -> str:
        """
        Converte URLs padrão do Railway / Heroku ('postgresql://' ou 'postgres://')
        para o formato compatível com psycopg3 ('postgresql+psycopg://').
        """
        if isinstance(v, str):
            if v.startswith("postgres://"):
                return v.replace("postgres://", "postgresql+psycopg://", 1)
            if v.startswith("postgresql://") and not v.startswith("postgresql+psycopg://"):
                return v.replace("postgresql://", "postgresql+psycopg://", 1)
        return v

    database_pool_size: int = 20  # Conexões ativas permanentes mantidas no pool
    database_max_overflow: int = 20  # Conexões adicionais permitidas durante picos (total: 40)
    database_pool_timeout: int = (
        15  # Segundos de espera máxima por conexão livre antes de TimeoutError
    )
    database_pool_pre_ping: bool = True  # Validação de liveness antes de reusar conexão do pool
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret: str = "change-me-super-secret-key-that-is-at-least-32-bytes-long"
    cors_origins: list[str] = [
        "http://localhost:3000",
        "http://localhost:5173",
        "http://localhost:8000",
    ]

    @field_validator("cors_origins", mode="after")
    @classmethod
    def clean_cors_origins(cls, v: list[str]) -> list[str]:
        """Remove barras finais (trailing slashes) para evitar divergência no header Origin do CORS."""
        return [origin.rstrip("/") for origin in v]

    access_token_expire_minutes: int = 15  # Reduzido para 15 min (minimiza a janela de exposição)
    refresh_token_expire_days: int = 7  # 7 dias para o Refresh Token
    cookie_secure: bool = False  # True em produção (HTTPS apenas)
    cookie_samesite: Literal["lax", "none", "strict"] = (
        "lax"  # "strict" em produção, "lax" em desenvolvimento
    )

    @property
    def refresh_cookie_name(self) -> str:
        """
        RFC 6265bis: Em produção segura (HTTPS), utiliza o prefixo restritivo '__Host-'.
        Isso bloqueia sobrescritas por subdomínios e força o motor do navegador a exigir Secure=True.
        Em ambiente de desenvolvimento sem SSL, utiliza 'refresh_token'.
        """
        return "__Host-refresh_token" if self.cookie_secure else "refresh_token"

    # E-mail / Provedor Resend
    resend_api_key: str = ""  # Chave de API do Resend (ex: re_123456789)
    mail_domain: str = "rodrigoacm.com"  # Domínio padrão para envio de e-mails
    mail_from_prefix: str = "noreply"  # Prefixo do e-mail (ex: noreply -> noreply@rodrigoacm.com)
    mail_from_name: str = "Locus"  # Nome de exibição do remetente nos clientes de e-mail
    email_from: str = (
        ""  # Sobrescreve a composição automática caso fornecido explicitamente no .env
    )

    @model_validator(mode="after")
    def _assemble_email_from(self) -> "Settings":
        """
        Monta o remetente oficial de e-mail de forma dinâmica e desacoplada:
        1. Se `email_from` estiver preenchido expressamente no .env, utiliza-o diretamente.
        2. Se houver `mail_domain`, monta no padrão RFC: "Nome <prefixo@dominio>".
        3. Caso contrário, faz fallback seguro para 'onboarding@resend.dev' para testes locais.
        """
        if not self.email_from or not self.email_from.strip():
            domain = self.mail_domain.strip() if self.mail_domain else ""
            prefix = self.mail_from_prefix.strip() if self.mail_from_prefix else "noreply"
            name = self.mail_from_name.strip() if self.mail_from_name else self.app_name

            if domain:
                address = f"{prefix}@{domain}"
                self.email_from = f"{name} <{address}>" if name else address
            else:
                self.email_from = "onboarding@resend.dev"
        return self

    @property
    def mail_from_address(self) -> str:
        """Retorna apenas o endereço puro de e-mail (ex: noreply@rodrigoacm.com)."""
        domain = self.mail_domain.strip() if self.mail_domain else ""
        prefix = self.mail_from_prefix.strip() if self.mail_from_prefix else "noreply"
        return f"{prefix}@{domain}" if domain else "onboarding@resend.dev"

    frontend_url: str = "http://localhost:3000"  # URL base do frontend para montar links de aceite
    mcp_public_base_url: str = "http://127.0.0.1:8000"
    # Clientes OAuth do MCP são registro aberto. O TTL esvazia o Redis; o teto segura uma rajada.
    mcp_oauth_client_ttl_seconds: int = 30 * 24 * 60 * 60
    mcp_oauth_client_cap: int = 1000
    mcp_oauth_login_rate_limit: str = "5/minute"
    mcp_oauth_register_rate_limit: str = "10/minute"
    invite_expire_hours: int = 72  # Tempo de expiração do convite em horas
    password_reset_expire_minutes: int = (
        15  # Tempo de expiração do código de recuperação em minutos
    )
    password_reset_token_expire_minutes: int = (
        10  # Tempo de expiração do token de redefinição (etapa 2 -> 3) em minutos
    )

    # Firebase Cloud Messaging
    firebase_credentials_path: str = "credentials/firebase-service-account.json"
    firebase_credentials_json: str = ""  # Conteúdo JSON inline (para produção / CI-CD)

    # Celery
    celery_broker_url: str = ""  # Se vazio, utiliza redis_url como fallback
    celery_result_backend: str = ""  # Se vazio, utiliza redis_url como fallback

    # Cloudflare R2 — Object Storage (evidências fotográficas)
    cloudflare_r2_account_id: str = ""
    cloudflare_r2_access_key_id: str = ""
    cloudflare_r2_secret_access_key: str = ""
    cloudflare_r2_bucket_name: str = "classroom-evidence"
    cloudflare_r2_public_url: str = ""  # Ex: https://pub-XXXX.r2.dev

    # AWS (ou LocalStack). Tudo vazio/r2 mantém R2, Redis e o JWT_SECRET do .env.
    storage_provider: Literal["r2", "s3"] = "r2"
    aws_endpoint_url: str = ""  # http://localhost:4566 no LocalStack; vazio = AWS real
    aws_region: str = "us-east-1"
    aws_access_key_id: str = ""  # Vazio = o boto3 procura a credencial sozinho
    aws_secret_access_key: str = ""
    s3_bucket_name: str = "classroom-evidence"
    s3_public_url: str = ""  # Vazio = montada a partir do endpoint ou da região
    sqs_queue_url: str = ""  # Preenchida, a fila do Celery sai do Redis e vai para o SQS
    jwt_secret_id: str = ""  # Preenchido, o JWT_SECRET vem do Secrets Manager

    @model_validator(mode="after")
    def _load_jwt_secret(self) -> "Settings":
        if self.jwt_secret_id:
            from infra.aws import secrets

            self.jwt_secret = secrets.read_secret(
                self.jwt_secret_id,
                region=self.aws_region,
                endpoint_url=self.aws_endpoint_url,
                access_key_id=self.aws_access_key_id,
                secret_access_key=self.aws_secret_access_key,
            )
        return self

    # Limpeza de uploads de evidência: tempo máximo que uma foto pode ficar `pending`
    # (enviada, mas sem confirmação de presença) antes de ser apagada do storage.
    evidence_upload_ttl_minutes: int = 120

    # Módulo de relatórios — estratégia de paralelismo
    report_strategy: str = "process_pool"  # "sequential" | "process_pool" | "thread_pool_numpy"
    report_max_workers: int = 0  # 0 = usar cpu_budget() automaticamente

    # Assistente IA (Locus Help Assistant — Gemini + RAG)
    gemini_api_key: str = ""
    gemini_chat_model: str = "gemini-3.5-flash-lite"
    gemini_embedding_model: str = "gemini-embedding-001"
    assistant_rate_limit: str = "20/minute"

    # OpenTelemetry. Vazio desliga o export; a API sobe sem Jaeger.
    otel_service_name: str = "classroom-api"
    otel_exporter_otlp_endpoint: str = ""

    @property
    def effective_celery_broker(self) -> str:
        if self.sqs_queue_url:
            return self._sqs_broker_url()
        return self.celery_broker_url or self.redis_url

    def _sqs_broker_url(self) -> str:
        """sqs://chave:senha@host:porta. Sem endpoint, o kombu usa a AWS real."""
        credentials = ""
        if self.aws_access_key_id:
            key = quote(self.aws_access_key_id, safe="")
            secret = quote(self.aws_secret_access_key, safe="")
            credentials = f"{key}:{secret}@"
        return f"sqs://{credentials}{urlsplit(self.aws_endpoint_url).netloc}"

    @property
    def effective_celery_backend(self) -> str:
        return self.celery_result_backend or self.redis_url

    @property
    def r2_endpoint_url(self) -> str:
        return f"https://{self.cloudflare_r2_account_id}.r2.cloudflarestorage.com"


settings = Settings()
