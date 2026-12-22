from config.settings import Settings
from infra.storage.r2_storage_service import R2StorageService
from infra.storage.s3_storage_service import S3StorageService
from infra.storage.storage_factory import create_storage_service


def make_settings(**values: str) -> Settings:
    base = {"storage_provider": "r2", "sqs_queue_url": "", "jwt_secret_id": ""}
    return Settings(_env_file=None, **{**base, **values})


def test_r2_is_the_default() -> None:
    config = make_settings(cloudflare_r2_account_id="acc")

    service = create_storage_service(config)

    assert type(service) is R2StorageService


def test_s3_provider_talks_to_the_configured_endpoint() -> None:
    config = make_settings(
        storage_provider="s3",
        aws_endpoint_url="http://localhost:4566",
        aws_access_key_id="key",
        aws_secret_access_key="secret",
    )

    service = create_storage_service(config)

    assert isinstance(service, S3StorageService)
    assert service._client.meta.endpoint_url == "http://localhost:4566"
    assert service.public_url("pending/a.jpg") == (
        "http://localhost:4566/classroom-evidence/pending/a.jpg"
    )


def test_s3_without_endpoint_points_to_real_aws() -> None:
    config = make_settings(storage_provider="s3", aws_region="sa-east-1")

    service = create_storage_service(config)

    assert service.public_url("x.jpg") == (
        "https://classroom-evidence.s3.sa-east-1.amazonaws.com/x.jpg"
    )
