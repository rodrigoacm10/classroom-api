import sys
from pathlib import Path

# Garante que a pasta 'src' esteja no sys.path
src_dir = str(Path(__file__).resolve().parent.parent.parent)
if src_dir not in sys.path:
    sys.path.insert(0, src_dir)

from celery import Celery
from celery.schedules import crontab
from celery.signals import worker_init, worker_process_init

from config.settings import settings
from infra.tasks.sqs_broker import sqs_celery_config

celery_app = Celery(
    "classroom_tasks",
    broker=settings.effective_celery_broker,
    backend=settings.effective_celery_backend,
    include=[
        "infra.tasks.notification_tasks",
        "infra.tasks.attendance_tasks",
        "infra.tasks.email_tasks",
    ],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=4,
    beat_schedule={
        "close-expired-attendance-sessions-every-minute": {
            "task": "attendance.close_expired_sessions",
            "schedule": crontab(minute="*"),
        },
        "cleanup-expired-evidence-uploads-hourly": {
            "task": "attendance.cleanup_expired_evidence_uploads",
            "schedule": crontab(minute=0),
        },
    },
)

# Vazio quando SQS_QUEUE_URL não está preenchida (a fila continua no Redis).
celery_app.conf.update(sqs_celery_config(settings))


@worker_init.connect
@worker_process_init.connect
def init_worker(**kwargs: object) -> None:
    """
    Executado uma única vez quando cada processo worker é iniciado.
    Garante que o Firebase SDK esteja inicializado ANTES de qualquer task rodar.
    """
    import logging

    from infra.firebase.client import init_firebase

    try:
        init_firebase()
    except Exception as err:
        logging.getLogger(__name__).warning("Erro na inicialização do Firebase no worker: %s", err)
