"""Leitura de segredo no AWS Secrets Manager (ou no LocalStack)."""

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError


def read_secret(
    secret_id: str,
    *,
    region: str,
    endpoint_url: str = "",
    access_key_id: str = "",
    secret_access_key: str = "",
) -> str:
    """
    Devolve o texto do segredo. Falha na subida do processo se não conseguir ler:
    seguir com o valor do .env esconderia que a infra está fora do ar.
    """
    client = boto3.client(
        "secretsmanager",
        region_name=region,
        endpoint_url=endpoint_url or None,
        # Vazio deixa o boto3 achar a credencial sozinho (perfil ou role na AWS).
        aws_access_key_id=access_key_id or None,
        aws_secret_access_key=secret_access_key or None,
        config=Config(connect_timeout=3, read_timeout=5, retries={"max_attempts": 2}),
    )
    try:
        return client.get_secret_value(SecretId=secret_id)["SecretString"]
    except (BotoCoreError, ClientError) as err:
        raise RuntimeError(
            f"Não consegui ler o segredo '{secret_id}'. Se é o laboratório local, confira "
            "se o LocalStack está no ar e se o 'terraform apply' foi feito. Para voltar ao "
            ".env: uv run python scripts/localstack_env.py --off"
        ) from err
