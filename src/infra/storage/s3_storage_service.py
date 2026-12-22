"""Storage de evidências no Amazon S3 (ou no S3 do LocalStack)."""

import boto3
from botocore.config import Config

from config.settings import Settings
from infra.storage.r2_storage_service import R2StorageService


class S3StorageService(R2StorageService):
    """
    O R2 fala o protocolo do S3, então upload, delete e copy são os mesmos.
    Só muda para onde o cliente aponta e como a URL pública é montada.
    """

    def __init__(self, config: Settings) -> None:
        self._client = boto3.client(
            "s3",
            region_name=config.aws_region,
            endpoint_url=config.aws_endpoint_url or None,
            aws_access_key_id=config.aws_access_key_id or None,
            aws_secret_access_key=config.aws_secret_access_key or None,
            config=Config(
                signature_version="s3v4",
                # No LocalStack o bucket vai no caminho: localhost:4566/bucket/chave.
                s3={"addressing_style": "path" if config.aws_endpoint_url else "auto"},
            ),
        )
        self._bucket = config.s3_bucket_name
        self._public_url = (config.s3_public_url or _default_public_url(config)).rstrip("/")


def _default_public_url(config: Settings) -> str:
    if config.aws_endpoint_url:
        return f"{config.aws_endpoint_url.rstrip('/')}/{config.s3_bucket_name}"
    return f"https://{config.s3_bucket_name}.s3.{config.aws_region}.amazonaws.com"
