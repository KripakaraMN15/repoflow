import sys
from pathlib import Path

import pytest

from repoflow.core.workspace import RepoFlowError
from repoflow.sandbox import docker, tools


@pytest.fixture
def local_env(tmp_path, monkeypatch):
    monkeypatch.setenv("REPOFLOW_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("REPOFLOW_SANDBOX", "local")


def test_build_docker_cmd_isolated_by_default():
    root = Path("/work/demo/proj")
    cmd = docker.build_docker_cmd(
        ["python", "-m", "pytest", f"{root}/tests/x.py"],
        root,
        "python:3.12-slim",
        user="1000:1000",
        name="rf-1",
    )
    assert cmd[:3] == ["docker", "run", "--rm"]
    assert f"type=bind,source={root},target=/repo" in cmd
    assert cmd[cmd.index("--network") + 1] == "none"
    for flag, value in [
        ("--memory", "2g"),
        ("--memory-swap", "2g"),
        ("--cpus", "2"),
        ("--pids-limit", "512"),
        ("--security-opt", "no-new-privileges"),
        ("--cap-drop", "ALL"),
        ("--user", "1000:1000"),
        ("--name", "rf-1"),
        ("-w", "/repo"),
    ]:
        assert cmd[cmd.index(flag) + 1] == value
    image_at = cmd.index("python:3.12-slim")
    assert cmd[image_at + 1 :] == ["python", "-m", "pytest", "/repo/tests/x.py"]


def test_build_docker_cmd_mounts_git_dir_readonly(tmp_path):
    (tmp_path / ".git").mkdir()
    cmd = docker.build_docker_cmd(["python", "-V"], tmp_path, "python:3.12-slim")
    assert f"type=bind,source={tmp_path / '.git'},target=/repo/.git,readonly" in cmd


def test_build_docker_cmd_network_and_windows_paths():
    root = Path(r"D:\ws\demo\proj")
    cmd = docker.build_docker_cmd(["py", f"--junitxml={root}\\out\\r.xml"], root, "img", network=True)
    assert cmd[cmd.index("--network") + 1] == "bridge"
    assert "--user" not in cmd
    assert cmd[-1] == "--junitxml=/repo/out/r.xml"


def test_python_exe_per_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("REPOFLOW_SANDBOX", "docker")
    assert docker.python_exe(tmp_path) == "/repo/.rfvenv/bin/python"
    monkeypatch.setenv("REPOFLOW_SANDBOX", "off")
    with pytest.raises(RepoFlowError):
        docker.python_exe(tmp_path)


def test_docker_unavailable_raises(tmp_path, monkeypatch):
    monkeypatch.setenv("REPOFLOW_SANDBOX", "docker")
    monkeypatch.setattr(docker, "docker_available", lambda: False)
    with pytest.raises(RepoFlowError, match="Docker is not running"):
        docker.run_sandboxed(["python", "-V"], tmp_path)


def test_env_flavor_mismatch(tmp_path, monkeypatch):
    monkeypatch.setenv("REPOFLOW_SANDBOX", "docker")
    (tmp_path / ".rfvenv" / "Scripts").mkdir(parents=True)
    with pytest.raises(RepoFlowError, match="Delete the .rfvenv"):
        docker.ensure_env(tmp_path)


def test_local_run_sandboxed(tmp_path, local_env):
    r = docker.run_sandboxed([sys.executable, "-c", "print('hi')"], tmp_path)
    assert r.ok and r.stdout.strip() == "hi"


def test_status_local_warns(local_env):
    s = tools.status()
    assert s["mode"] == "local" and s["docker_available"] is None
    assert any("NOT isolated" in w for w in s["warnings"])
