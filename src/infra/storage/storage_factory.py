"""Escolhe onde as fotos de evidência são gravadas (STORAGE_PROVIDER)."""

from config.settings import Settings, settings
from infra.storage.r2_storage_service import R2StorageService
from infra.storage.s3_storage_service import S3StorageService
from infra.storage.storage_service import StorageService


def create_storage_service(config: Settings = settings) -> StorageService:
    if config.storage_provider == "s3":
        return S3StorageService(config)
    return R2StorageService()
