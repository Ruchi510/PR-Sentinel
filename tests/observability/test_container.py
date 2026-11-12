import re
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
DOCKERFILE = (REPO / "Dockerfile").read_text(encoding="utf-8")
COMPOSE = yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))
APP = COMPOSE["services"]["app"]

FROM_LINES = [line for line in DOCKERFILE.splitlines() if line.startswith("FROM ")]


def test_the_image_is_built_in_two_stages():
    assert len(FROM_LINES) == 2


@pytest.mark.parametrize("line", FROM_LINES, ids=lambda line: line.split()[1].split(":")[0])
def test_every_base_image_is_pinned_by_digest(line):
    """A tag moves. A rebuild a year from now should produce the same image."""
    assert re.search(r"@sha256:[0-9a-f]{64}", line), f"not digest pinned: {line}"


def test_the_runtime_never_runs_as_root():
    assert "USER sentinel" in DOCKERFILE
    assert DOCKERFILE.rindex("USER sentinel") > DOCKERFILE.rindex("COPY")


def test_the_container_cannot_gain_privileges():
    assert "no-new-privileges:true" in APP.get("security_opt", [])


def test_the_container_drops_every_capability_it_does_not_need():
    assert APP.get("cap_drop") == ["ALL"]


def test_the_root_filesystem_is_read_only():
    """The app writes only to its data volume, so nothing else needs to be writable."""
    assert APP.get("read_only") is True


def test_a_read_only_root_still_leaves_somewhere_to_write():
    assert APP.get("tmpfs"), "a read-only root with no tmpfs breaks anything using a temp file"


def test_the_data_volume_is_still_writable():
    assert any(mount.endswith(":/data") for mount in APP.get("volumes", []))


def test_the_image_declares_a_healthcheck():
    assert "HEALTHCHECK" in DOCKERFILE


def test_the_build_tool_is_not_in_the_runtime_layer():
    runtime = DOCKERFILE[DOCKERFILE.rindex("FROM ") :]

    assert "uv sync" not in runtime
    assert 'MCP_SERVER_COMMAND="pr-sentinel-mcp"' in runtime
