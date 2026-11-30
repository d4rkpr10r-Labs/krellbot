"""The container image keeps the loopback, paper-only and /data rules.

These tests read the repo-root ``Dockerfile`` and ``.dockerignore`` as text.
They never call Docker or the network. The entrypoint the Dockerfile writes
(a heredoc) is extracted and run with ``sh`` against a fake ``krellbot`` so
its argument handling is pinned by behaviour, not by wording.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DOCKERFILE = ROOT / "Dockerfile"
DOCKERIGNORE = ROOT / ".dockerignore"
SMOKE = ROOT / "scripts" / "ci_smoke_container.sh"

DATA = "/data"
UID = "10001"
PORT = "8765"

_DIGEST_RE = re.compile(r"@sha256:[0-9a-f]{64}$")
_SECRET_NAME_RE = re.compile(r"KEY|SECRET|TOKEN|PASSW|AUTH|CREDENTIAL|COOKIE|SESSION", re.IGNORECASE)
_HEREDOC_RE = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
_INSTALL_RE = re.compile(r"\b(apt-get|apt|apk|dnf|yum|microdnf)\s+(\S+\s+)*install\b|\bpip3?\s+install\b|\buv\s+pip\b")


@dataclass(frozen=True)
class Instruction:
    keyword: str
    args: str
    heredoc: str | None = None


def _parse(text: str) -> list[Instruction]:
    """Split a Dockerfile into instructions: joins continuations, keeps heredoc bodies."""

    lines = text.splitlines()
    out: list[Instruction] = []
    buf = ""
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        stripped = line.strip()
        if stripped.startswith("#") or (not buf and not stripped):
            continue
        if line.rstrip().endswith("\\"):
            buf += line.rstrip()[:-1] + " "
            continue
        buf += line
        keyword, _, rest = buf.strip().partition(" ")
        rest = rest.strip()
        body = None
        match = _HEREDOC_RE.search(rest)
        if match:
            terminator = match.group(2)
            body_lines: list[str] = []
            while i < len(lines) and lines[i].strip() != terminator:
                body_lines.append(lines[i])
                i += 1
            i += 1
            body = "\n".join(body_lines) + "\n"
        out.append(Instruction(keyword.upper(), rest, body))
        buf = ""
    return out


def _stages(instructions: list[Instruction]) -> list[list[Instruction]]:
    stages: list[list[Instruction]] = []
    for ins in instructions:
        if ins.keyword == "FROM":
            stages.append([])
        if stages:
            stages[-1].append(ins)
    return stages


def _env(stage: list[Instruction]) -> dict[str, str]:
    env: dict[str, str] = {}
    for ins in stage:
        if ins.keyword != "ENV":
            continue
        tokens = shlex.split(ins.args)
        if tokens and "=" not in tokens[0]:
            env[tokens[0]] = " ".join(tokens[1:])
            continue
        for token in tokens:
            name, _, value = token.partition("=")
            env[name] = value
    return env


def _exec_form(args: str) -> list[str]:
    import json

    value = json.loads(args)
    assert isinstance(value, list) and all(isinstance(v, str) for v in value), args
    return value


@pytest.fixture(scope="module")
def instructions() -> list[Instruction]:
    assert DOCKERFILE.is_file(), "the repo root has a Dockerfile"
    return _parse(DOCKERFILE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def final(instructions: list[Instruction]) -> list[Instruction]:
    return _stages(instructions)[-1]


def _stage_names(instructions: list[Instruction]) -> set[str]:
    names = set()
    for ins in instructions:
        if ins.keyword == "FROM":
            parts = ins.args.split()
            if len(parts) >= 3 and parts[-2].upper() == "AS":
                names.add(parts[-1])
    return names


def _heredoc_file(final: list[Instruction], target: str) -> str:
    """Return the body of the file a COPY heredoc in the final stage writes to ``target``."""

    for ins in final:
        if ins.keyword == "COPY" and ins.heredoc is not None and ins.args.split()[-1] == target:
            assert "--chmod=0755" in ins.args, f"{target} is executable and root-owned"
            return ins.heredoc
    raise AssertionError(f"{target} is written by a COPY heredoc in the final stage")


def _entrypoint(final: list[Instruction]) -> tuple[str, str]:
    """Return (path, script body) of the program the default command runs."""

    cmds = [ins for ins in final if ins.keyword == "CMD"]
    assert len(cmds) == 1, "the final stage has exactly one CMD"
    argv = _exec_form(cmds[0].args)
    assert len(argv) == 1, f"the default command takes no arguments: {argv}"
    return argv[0], _heredoc_file(final, argv[0])


# ---- build ---------------------------------------------------------------


def test_image_builds_in_stages_from_bases_pinned_by_version_and_digest(instructions):
    stages = _stages(instructions)
    assert len(stages) >= 2, "multi-stage: the frontend and Python builds stay out of the runtime"
    local = _stage_names(instructions)
    external = [ins.args.split()[0] for ins in instructions if ins.keyword == "FROM"]
    external += [
        m.group(1)
        for ins in instructions
        if ins.keyword == "COPY"
        for m in [re.search(r"--from=(\S+)", ins.args)]
        if m and m.group(1) not in local
    ]
    external = [ref for ref in external if ref not in local]
    assert external, "the image starts from published base images"
    for ref in external:
        assert not ref.startswith("--platform"), ref
        assert _DIGEST_RE.search(ref), f"{ref} is pinned by digest"
        name_tag = _DIGEST_RE.sub("", ref)
        assert ":" in name_tag.rsplit("/", 1)[-1], f"{ref} names a version tag"
        tag = name_tag.rsplit(":", 1)[-1]
        assert tag != "latest" and re.match(r"\d+\.\d+", tag), f"{ref} is a version tag, not {tag!r}"


def test_python_dependencies_install_from_the_lockfile_without_dev_tools(instructions):
    runs = [ins.args for ins in instructions if ins.keyword == "RUN"]
    syncs = [r for r in runs if "uv sync" in r]
    assert syncs, "the Python stage installs with uv sync"
    for run in syncs:
        assert "--frozen" in run, f"uv sync uses the lockfile as is: {run}"
        assert "--no-dev" in run, f"uv sync leaves dev tools out: {run}"
    for run in runs:
        assert not re.search(r"\bpip3?\s+install\b|\buv\s+pip\b|\buv\s+add\b|\buv\s+lock\b", run), run


def test_frontend_builds_from_its_lockfile(instructions):
    runs = [ins.args for ins in instructions if ins.keyword == "RUN"]
    assert any(re.search(r"\bnpm ci\b", r) for r in runs), "the frontend installs with npm ci"
    assert any("npm run build" in r for r in runs), "the frontend is built in the image"
    for run in runs:
        assert not re.search(r"\bnpm (install|i|update)\b", run), run


# ---- runtime -------------------------------------------------------------


def test_final_image_runs_as_a_fixed_non_root_user(final):
    users = [ins.args for ins in final if ins.keyword == "USER"]
    assert users, "the final stage sets USER"
    assert users[-1] == f"{UID}:{UID}", "numeric uid:gid so runtimes can prove non-root"
    runs = " ".join(ins.args for ins in final if ins.keyword == "RUN")
    assert re.search(rf"groupadd\b[^;&]*--gid {UID}\b", runs), "the group has the fixed gid"
    assert re.search(rf"useradd\b[^;&]*--uid {UID}\b", runs), "the user has the fixed uid"


def test_data_folder_is_the_only_volume_and_the_krellbot_home(final):
    env = _env(final)
    assert env.get("KRELLBOT_HOME") == DATA
    assert env.get("HOME") == DATA, "anything written under ~ lands in the volume too"
    volumes = [ins.args for ins in final if ins.keyword == "VOLUME"]
    assert len(volumes) == 1
    assert _exec_form(volumes[0]) == [DATA]
    runs = " ".join(ins.args for ins in final if ins.keyword == "RUN")
    assert re.search(rf"-o {UID} -g {UID} -m 0?700 {DATA}\b", runs), "/data is owned by the user, mode 0700"


def test_image_exposes_no_port_and_never_widens_the_bind(instructions):
    assert not [ins for ins in instructions if ins.keyword == "EXPOSE"]
    text = DOCKERFILE.read_text(encoding="utf-8")
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert "--host" not in code
    assert "0.0.0.0" not in code
    assert "[::]" not in code


def test_image_sets_no_secret_shaped_env_or_arg(instructions):
    for ins in instructions:
        if ins.keyword == "ARG":
            name = ins.args.split("=", 1)[0].strip()
            assert not _SECRET_NAME_RE.search(name), f"ARG {name} looks like a secret"
    for stage in _stages(instructions):
        for name in _env(stage):
            assert not _SECRET_NAME_RE.search(name), f"ENV {name} looks like a secret"
            assert not name.startswith("KRELLBOT_TAILSCALE_"), "the Tailscale options come from the run, not the image"


def test_image_keeps_live_trading_off(final):
    assert _env(final).get("KRELLBOT_ENABLE_LIVE") == "0"
    assert not re.search(r"KRELLBOT_ENABLE_LIVE\s*=\s*['\"]?1", DOCKERFILE.read_text(encoding="utf-8"))


def test_final_stage_installs_no_packages(final):
    for ins in final:
        if ins.keyword == "RUN":
            assert not _INSTALL_RE.search(ins.args), f"the runtime adds no packages (no extra listeners): {ins.args}"


def test_healthcheck_reads_the_loopback_capabilities_route_in_both_access_modes(final):
    checks = [ins.args for ins in final if ins.keyword == "HEALTHCHECK"]
    assert len(checks) == 1
    options, _, command = checks[0].partition("CMD")
    assert "--interval=" in options
    argv = _exec_form(command.strip())
    assert len(argv) == 1
    body = _heredoc_file(final, argv[0])
    assert body.startswith("#!/usr/local/bin/python3\n"), "stdlib only, no curl in the image"
    assert f'HTTPConnection("127.0.0.1", {PORT}' in body
    assert "/api/v1/capabilities" in body
    assert "live_orders" in body
    assert "doctor" not in body, "doctor checks a public clock and warns on the container keychain"
    assert set(re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", body)) == {"127.0.0.1"}
    # Under the Tailscale options every request needs the owner login, so the
    # workstation's own 403 is the healthy answer there.
    assert "KRELLBOT_TAILSCALE_ORIGIN" in body and "KRELLBOT_TAILSCALE_USER" in body
    assert "Tailscale owner login required" in body


def test_default_command_starts_the_workstation_on_loopback_port_8765(final):
    path, body = _entrypoint(final)
    assert path.startswith("/usr/local/bin/")
    assert body.startswith("#!/bin/sh\n")
    assert f"exec krellbot workstation --port {PORT}" in body
    assert not [ins for ins in final if ins.keyword == "ENTRYPOINT"], "CMD stays easy to replace"


# ---- entrypoint behaviour ------------------------------------------------


def _run_entrypoint(final, tmp_path: Path, env: dict[str, str], *args: str) -> tuple[int, list[str], str, str]:
    _, body = _entrypoint(final)
    script = tmp_path / "entrypoint.sh"
    script.write_text(body, encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    record = tmp_path / "argv"
    fake = bin_dir / "krellbot"
    fake.write_text(
        '#!/bin/sh\nprintf "%s\\n" "live=$KRELLBOT_ENABLE_LIVE" "$@" > "$RECORD"\n',
        encoding="utf-8",
    )
    fake.chmod(0o755)
    run_env = {"PATH": f"{bin_dir}{os.pathsep}/usr/bin{os.pathsep}/bin", "RECORD": str(record), **env}
    proc = subprocess.run(
        ["sh", str(script), *args],
        env=run_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    argv = record.read_text(encoding="utf-8").splitlines() if record.exists() else []
    live = argv.pop(0) if argv else ""
    return proc.returncode, argv, live, proc.stderr


posix_only = pytest.mark.skipif(sys.platform == "win32", reason="the entrypoint is a POSIX sh script")


@posix_only
def test_entrypoint_starts_the_plain_loopback_workstation_without_tailscale(final, tmp_path):
    rc, argv, live, _ = _run_entrypoint(final, tmp_path, {})
    assert rc == 0
    assert argv == ["workstation", "--port", PORT]
    assert live == "live=0"


@posix_only
def test_entrypoint_passes_both_tailscale_options_when_both_are_set(final, tmp_path):
    origin = "https://box.example-tailnet.ts.net"
    user = "person@example.com"
    rc, argv, _, _ = _run_entrypoint(
        final,
        tmp_path,
        {"KRELLBOT_TAILSCALE_ORIGIN": origin, "KRELLBOT_TAILSCALE_USER": user},
    )
    assert rc == 0
    assert argv == ["workstation", "--port", PORT, "--tailscale-origin", origin, "--tailscale-user", user]


@posix_only
@pytest.mark.parametrize(
    "env",
    [
        {"KRELLBOT_TAILSCALE_ORIGIN": "https://box.example-tailnet.ts.net"},
        {"KRELLBOT_TAILSCALE_USER": "person@example.com"},
        {"KRELLBOT_TAILSCALE_ORIGIN": "https://box.example-tailnet.ts.net", "KRELLBOT_TAILSCALE_USER": ""},
    ],
)
def test_entrypoint_refuses_a_lone_tailscale_option(final, tmp_path, env):
    rc, argv, _, stderr = _run_entrypoint(final, tmp_path, env)
    assert rc != 0
    assert argv == [], "the workstation does not start half-configured"
    assert "KRELLBOT_TAILSCALE_ORIGIN" in stderr and "KRELLBOT_TAILSCALE_USER" in stderr


@posix_only
def test_entrypoint_forces_live_off_and_ignores_extra_arguments(final, tmp_path):
    rc, argv, live, _ = _run_entrypoint(final, tmp_path, {"KRELLBOT_ENABLE_LIVE": "1"}, "--host", "0.0.0.0")
    assert rc == 0
    assert live == "live=0"
    assert argv == ["workstation", "--port", PORT]


# ---- build context and smoke ---------------------------------------------


def test_dockerignore_sends_only_the_build_inputs():
    assert DOCKERIGNORE.is_file()
    rules = [
        line.strip()
        for line in DOCKERIGNORE.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert rules[0] == "*", "deny everything first, then name what the build needs"
    included = {rule[1:].rstrip("/") for rule in rules if rule.startswith("!")}
    assert included <= {"pyproject.toml", "uv.lock", "README.md", "LICENSE", "src", "frontend"}
    for needed in ("pyproject.toml", "uv.lock", "src", "frontend"):
        assert needed in included
    for excluded in ("frontend/node_modules", "frontend/dist", "**/.env", "**/.env.*"):
        assert excluded in rules, f"{excluded} stays out of the build context"


def test_smoke_script_builds_locally_and_never_publishes():
    assert SMOKE.is_file()
    text = SMOKE.read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/env bash\n")
    assert "set -euo pipefail" in text
    assert "docker build" in text and "docker diff" in text and "docker exec" in text
    assert "docker push" not in text
    assert not re.search(r"\s(-p|--publish|--publish-all|-P)\s", text), "the smoke publishes no port"
    if sys.platform != "win32":
        assert os.access(SMOKE, os.X_OK), "the smoke script is executable"


# ---- the scheduler container ---------------------------------------------

SCHEDULER_COMMAND = "krellbot service run --container"


def _header_comment() -> str:
    lines = []
    for line in DOCKERFILE.read_text(encoding="utf-8").splitlines():
        if not line.startswith("#"):
            break
        lines.append(line)
    return "\n".join(lines)


def test_dockerfile_header_names_the_scheduler_command():
    assert SCHEDULER_COMMAND in _header_comment()


def test_the_named_scheduler_command_is_the_cli_scheduler_entry(home, fresh_keyring, monkeypatch):
    """The command the header names reaches the container scheduler loop, not a usage error."""

    from krellbot import cli
    from krellbot.service import container

    seen: list = []

    def fake_run_loop(loop_home, **kwargs):
        seen.append(loop_home)
        return 0

    monkeypatch.setattr(container, "run_loop", fake_run_loop)
    assert cli.main(SCHEDULER_COMMAND.split()) == 0
    assert seen == [home]


def test_smoke_script_runs_the_scheduler_offline_on_a_shared_volume():
    text = SMOKE.read_text(encoding="utf-8")
    assert SCHEDULER_COMMAND in text
    assert "--offline-candles" in text, "the scheduler ticks a fixture, not the network"
    assert "--network none" in text
    assert "scheduler_heartbeat.json" in text
    assert "/api/v1/paper/health" in text
    assert "docker stop" in text
