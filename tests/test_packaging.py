import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"

PROBE = (
    "import config, agent, mcp_server, approval\n"
    "print(config.__file__)\n"
    "print(agent.__file__)\n"
    "print(mcp_server.__file__)\n"
    "print(approval.__file__)\n"
)


def resolved_module_paths(cwd: Path) -> list[Path]:
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    result = subprocess.run(
        [sys.executable, "-c", PROBE],
        capture_output=True,
        text=True,
        cwd=cwd,
        env=env,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    # Paths here contain a space, so split on lines rather than whitespace.
    return [Path(line) for line in result.stdout.splitlines() if line.strip()]


def test_the_installed_package_resolves_to_the_working_copy(tmp_path):
    # pytest puts src on sys.path itself, so only a subprocess can catch an
    # install that copied files instead of pointing at them.
    for path in resolved_module_paths(tmp_path):
        assert path.resolve().is_relative_to(SRC), f"{path} is not the working copy"


def test_no_stale_copy_of_a_top_level_module_sits_in_site_packages(tmp_path):
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    result = subprocess.run(
        [sys.executable, "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])"],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env=env,
        check=False,
    )
    site_packages = Path(result.stdout.strip())

    assert not (site_packages / "config.py").exists()
    assert not (site_packages / "approval.py").exists()
