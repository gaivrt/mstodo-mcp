from pathlib import Path

import pytest
import write_rules


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def no_real_account(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep every test away from the real sign-in: the data directory is a temporary one."""
    monkeypatch.setenv("MSTODO_DATA_DIR", str(tmp_path / "mstodo-data"))


@pytest.fixture(autouse=True)
def no_request_that_graph_gets_wrong():
    """Fail the test whose server sent, for a due date or a repetition, what breaks a rule."""
    write_rules.SEEN.clear()
    yield
    assert not write_rules.SEEN, "\n".join(write_rules.SEEN)
