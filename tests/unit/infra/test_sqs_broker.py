from kombu import Connection

from config.settings import Settings
from infra.tasks.sqs_broker import sqs_celery_config

QUEUE_URL = "http://sqs.us-east-1.localhost.localstack.cloud:4566/000000000000/locus-tasks"


def make_settings(**values: str) -> Settings:
    base = {"storage_provider": "r2", "sqs_queue_url": "", "jwt_secret_id": ""}
    return Settings(_env_file=None, **{**base, **values})


def test_without_queue_url_the_worker_stays_on_redis() -> None:
    config = make_settings(redis_url="redis://localhost:6379/0")

    assert config.effective_celery_broker == "redis://localhost:6379/0"
    assert sqs_celery_config(config) == {}


def test_queue_url_moves_only_the_broker_to_sqs() -> None:
    config = make_settings(
        sqs_queue_url=QUEUE_URL,
        redis_url="redis://localhost:6379/0",
        aws_endpoint_url="http://localhost:4566",
        aws_access_key_id="key",
        aws_secret_access_key="se/cr+et",
    )

    connection = Connection(config.effective_celery_broker)

    assert connection.transport_cls == "sqs"
    assert (connection.hostname, connection.port) == ("localhost", 4566)
    assert (connection.userid, connection.password) == ("key", "se/cr+et")
    assert config.effective_celery_backend == "redis://localhost:6379/0"


def test_celery_uses_the_queue_created_by_terraform() -> None:
    config = make_settings(
        sqs_queue_url=QUEUE_URL,
        aws_endpoint_url="http://localhost:4566",
        aws_region="us-east-1",
    )

    celery_config = sqs_celery_config(config)

    assert celery_config["task_default_queue"] == "locus-tasks"
    queues = celery_config["broker_transport_options"]["predefined_queues"]
    assert queues == {"locus-tasks": {"url": QUEUE_URL}}
