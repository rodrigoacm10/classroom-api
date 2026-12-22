from scripts.localstack_env import replace_block


def test_adds_the_block_and_keeps_existing_lines() -> None:
    result = replace_block("A=1\n", {"STORAGE_PROVIDER": "s3"})

    assert result.startswith("A=1\n")
    assert "STORAGE_PROVIDER=s3\n" in result


def test_running_twice_does_not_duplicate() -> None:
    once = replace_block("A=1\n", {"SQS_QUEUE_URL": "old"})

    twice = replace_block(once, {"SQS_QUEUE_URL": "new"})

    assert twice.count("SQS_QUEUE_URL=") == 1
    assert "SQS_QUEUE_URL=new" in twice


def test_off_restores_the_original_file() -> None:
    with_block = replace_block("A=1\nB=2\n", {"STORAGE_PROVIDER": "s3"})

    assert replace_block(with_block, None) == "A=1\nB=2\n"
