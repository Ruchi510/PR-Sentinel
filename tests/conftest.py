import pytest

from config import Settings


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)


@pytest.fixture
def metric():
    """Read one metric sample. Counters accumulate, so callers compare deltas."""
    from observability.metrics import REGISTRY

    def read(name: str, **labels: str) -> float:
        return REGISTRY.get_sample_value(name, labels or None) or 0.0

    return read
