from unittest.mock import patch

import pytest

from config.settings import Settings


def make_settings(**values: str) -> Settings:
    base = {"jwt_secret_id": ""}
    return Settings(_env_file=None, **{**base, **values})


def test_env_secret_is_kept_when_no_secret_id() -> None:
    config = make_settings(jwt_secret="from-env")

    assert config.jwt_secret == "from-env"


def test_secret_id_reads_from_secrets_manager() -> None:
    with patch("infra.aws.secrets.read_secret", return_value="from-aws") as read:
        config = make_settings(
            jwt_secret_id="locus/jwt-secret",
            jwt_secret="from-env",
            aws_endpoint_url="http://localhost:4566",
            aws_access_key_id="key",
            aws_secret_access_key="secret",
        )

    assert config.jwt_secret == "from-aws"
    assert read.call_args.args[0] == "locus/jwt-secret"


def test_unreachable_secrets_manager_stops_the_startup() -> None:
    with pytest.raises(RuntimeError, match="locus/jwt-secret"):
        make_settings(
            jwt_secret_id="locus/jwt-secret",
            aws_endpoint_url="http://127.0.0.1:1",
            aws_access_key_id="key",
            aws_secret_access_key="secret",
        )
