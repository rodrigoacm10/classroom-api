"""
Liga ou desliga o laboratório LocalStack no .env da API.

    uv run python scripts/localstack_env.py         # liga (depois do terraform apply)
    uv run python scripts/localstack_env.py --off   # volta para R2, Redis e JWT do .env

As chaves do usuário IAM mudam cada vez que o LocalStack é recriado, por isso
elas são lidas do 'terraform output' em vez de copiadas na mão.
"""

import json
import subprocess
import sys
from pathlib import Path

API_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = API_DIR / ".env"
TERRAFORM_DIR = API_DIR.parent / "infra" / "localstack"

BEGIN = "# >>> localstack (gerado por scripts/localstack_env.py)"
END = "# <<< localstack"


def replace_block(content: str, values: dict[str, str] | None) -> str:
    """Troca o bloco gerado dentro do .env. Com None, só remove."""
    if BEGIN in content and END in content:
        before, rest = content.split(BEGIN, 1)
        content = before + rest.split(END, 1)[1].removeprefix("\n")
    if values is None:
        return content
    if content and not content.endswith("\n"):
        content += "\n"
    lines = [BEGIN, *(f"{key}={value}" for key, value in values.items()), END]
    return content + "\n".join(lines) + "\n"


def read_terraform_values() -> dict[str, str]:
    result = subprocess.run(
        ["terraform", f"-chdir={TERRAFORM_DIR}", "output", "-json"],
        capture_output=True,
        text=True,
        check=True,
    )
    outputs = {name: item["value"] for name, item in json.loads(result.stdout).items()}
    if "jwt_secret_name" not in outputs:
        sys.exit("Rode 'terraform apply' em infra/localstack antes.")
    return {
        "STORAGE_PROVIDER": "s3",
        "AWS_ENDPOINT_URL": "http://localhost:4566",
        "AWS_REGION": outputs["aws_region"],
        "AWS_ACCESS_KEY_ID": outputs["evidence_writer_access_key_id"],
        "AWS_SECRET_ACCESS_KEY": outputs["evidence_writer_secret_access_key"],
        "S3_BUCKET_NAME": outputs["evidence_bucket_name"],
        "SQS_QUEUE_URL": outputs["task_queue_url"],
        "JWT_SECRET_ID": outputs["jwt_secret_name"],
    }


def main() -> None:
    off = "--off" in sys.argv[1:]
    values = None if off else read_terraform_values()
    content = ENV_FILE.read_text(encoding="utf-8") if ENV_FILE.exists() else ""
    ENV_FILE.write_text(replace_block(content, values), encoding="utf-8")
    state = "desligado" if off else "ligado"
    print(f"Laboratório {state} em {ENV_FILE}. Reinicie a API e o worker.")


if __name__ == "__main__":
    main()
