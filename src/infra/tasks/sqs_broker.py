"""Configuração do Celery quando a fila é o SQS (SQS_QUEUE_URL preenchida)."""

from typing import Any

from config.settings import Settings


def sqs_celery_config(config: Settings) -> dict[str, Any]:
    """Vazio quando a fila continua no Redis."""
    if not config.sqs_queue_url:
        return {}

    queue_name = config.sqs_queue_url.rstrip("/").rsplit("/", 1)[-1]
    return {
        "task_default_queue": queue_name,
        "broker_transport_options": {
            "region": config.aws_region,
            # Usa a fila criada pelo Terraform; o worker não cria nem lista filas.
            "predefined_queues": {queue_name: {"url": config.sqs_queue_url}},
            # Tempo que a mensagem fica invisível enquanto um worker a processa.
            # Precisa ser maior que o maior intervalo de retry (300 s).
            "visibility_timeout": 3600,
            # Long polling: espera a mensagem chegar em vez de perguntar sem parar.
            "wait_time_seconds": 10,
        },
        # Os comandos remotos do Celery usam broadcast, que o SQS não tem.
        "worker_enable_remote_control": False,
    }
