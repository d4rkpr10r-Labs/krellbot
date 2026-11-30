"""The compose stacks keep the loopback, paper-only and no-secrets rules.

These tests read ``deploy/docker/`` as text. They never call Docker, Tailscale
or the network. PyYAML is not a dependency, so a small parser below reads the
block-style subset the compose files are written in, and refuses anything else
(anchors, flow style, block scalars) rather than guess.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from krellbot.service import container as container_scheduler

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy" / "docker"
COMPOSE = DEPLOY / "compose.yaml"
COMPOSE_SSH = DEPLOY / "compose.ssh.yaml"
SERVE = DEPLOY / "tailscale-serve.json"
ENV_EXAMPLE = DEPLOY / ".env.example"
GITIGNORE = DEPLOY / ".gitignore"
README = DEPLOY / "README.md"

WORKSTATION_PROXY = "http://127.0.0.1:8765"
SCHEDULER_COMMAND = ["krellbot", "service", "run", "--container"]
AUTHKEY_SECRET = "/run/secrets/ts_authkey"

_SECRET_NAME_RE = re.compile(r"KEY|SECRET|TOKEN|PASSW|AUTH|CREDENTIAL|COOKIE|SESSION", re.IGNORECASE)
_TOKEN_SHAPES = (
    re.compile(r"tskey-"),  # Tailscale auth and API keys
    re.compile(r"\b(ghp|gho|ghs|github_pat|sk|xox[abp])[-_][A-Za-z0-9_-]{8,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\b[A-Fa-f0-9]{40,}\b"),
    re.compile(r"\b[A-Za-z0-9+/_-]{40,}={0,2}(?![A-Za-z0-9+/_=-])"),
)
_UNSUPPORTED_VALUE_STARTS = ("&", "*", "!", "|", ">", "[", "{", "%", "@", "`")


# --- a strict reader for the block-style YAML subset ------------------------


def _strip_comment(line: str) -> str:
    quote: str | None = None
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i].rstrip()
    return line.rstrip()


def _split_key(content: str) -> tuple[str, str] | None:
    """Split ``key: value`` at the first ``:`` (outside quotes) followed by a space or the end."""

    quote: str | None = None
    for i, ch in enumerate(content):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == ":" and (i + 1 == len(content) or content[i + 1] == " "):
            return content[:i].strip(), content[i + 1 :].strip()
    return None


def _scalar(text: str) -> str | None:
    if text in ("", "~", "null"):
        return None
    if text.startswith('"'):
        if len(text) < 2 or not text.endswith('"'):
            raise ValueError(f"unsupported YAML scalar: {text!r}")
        return json.loads(text)
    if text.startswith("'"):
        if len(text) < 2 or not text.endswith("'"):
            raise ValueError(f"unsupported YAML scalar: {text!r}")
        return text[1:-1].replace("''", "'")
    if text.startswith(_UNSUPPORTED_VALUE_STARTS) or text.startswith(("<<", "? ", "- ")):
        raise ValueError(f"unsupported YAML value: {text!r}")
    return text


def _load_yaml(text: str) -> object:
    """Parse block mappings, block sequences and plain or quoted scalars; refuse the rest.

    Every scalar stays a string (``true`` is ``"true"``), which is all these
    contract checks need.
    """

    lines: list[tuple[int, str]] = []
    for raw in text.splitlines():
        if raw.startswith(("---", "...", "%")):
            raise ValueError(f"unsupported YAML line: {raw!r}")
        line = _strip_comment(raw)
        if not line.strip():
            continue
        body = line.lstrip(" ")
        if body.startswith("\t") or "\t" in line[: len(line) - len(body)]:
            raise ValueError("tabs are not allowed in YAML indentation")
        lines.append((len(line) - len(body), body))
    if not lines:
        return None

    def block(i: int, indent: int) -> tuple[object, int]:
        if lines[i][1] == "-" or lines[i][1].startswith("- "):
            return sequence(i, indent)
        return mapping(i, indent)

    def nested(i: int, indent: int) -> tuple[object, int]:
        """The value of a ``key:`` or ``-`` with nothing after it on the line."""

        if i < len(lines) and lines[i][0] > indent:
            return block(i, lines[i][0])
        return None, i

    def sequence(i: int, indent: int) -> tuple[list[object], int]:
        items: list[object] = []
        while i < len(lines) and lines[i][0] == indent:
            content = lines[i][1]
            if not (content == "-" or content.startswith("- ")):
                break
            rest = content[1:].lstrip(" ")
            if not rest:
                value, i = nested(i + 1, indent)
            elif _split_key(rest) is not None and not rest.startswith(("'", '"')):
                column = indent + len(content) - len(rest)
                lines[i] = (column, rest)
                value, i = mapping(i, column)
            else:
                value, i = _scalar(rest), i + 1
            items.append(value)
        if i < len(lines) and lines[i][0] > indent:
            raise ValueError(f"unexpected indentation: {lines[i][1]!r}")
        return items, i

    def mapping(i: int, indent: int) -> tuple[dict[str, object], int]:
        out: dict[str, object] = {}
        while i < len(lines) and lines[i][0] == indent:
            content = lines[i][1]
            split = _split_key(content)
            if split is None or content.startswith("- "):
                raise ValueError(f"expected 'key: value', got {content!r}")
            key, rest = split
            key_value = _scalar(key)
            if not isinstance(key_value, str) or key_value in out:
                raise ValueError(f"bad or duplicate key: {key!r}")
            if rest:
                value, i = _scalar(rest), i + 1
            elif i + 1 < len(lines) and lines[i + 1][0] == indent and lines[i + 1][1].startswith("- "):
                value, i = sequence(i + 1, indent)
            else:
                value, i = nested(i + 1, indent)
            out[key_value] = value
        if i < len(lines) and lines[i][0] > indent:
            raise ValueError(f"unexpected indentation: {lines[i][1]!r}")
        return out, i

    value, end = block(0, lines[0][0])
    if end != len(lines):
        raise ValueError(f"unexpected line: {lines[end][1]!r}")
    return value


def _load(path: Path) -> dict[str, object]:
    assert path.is_file(), f"{path.relative_to(ROOT)} is missing"
    data = _load_yaml(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _services(path: Path) -> dict[str, dict[str, object]]:
    services = _load(path).get("services")
    assert isinstance(services, dict) and services
    return services  # type: ignore[return-value]


def _env(service: dict[str, object]) -> dict[str, str]:
    env = service.get("environment") or {}
    assert isinstance(env, dict), "write environment as a mapping, not a list"
    return env  # type: ignore[return-value]


def _krellbot_services(path: Path) -> dict[str, dict[str, object]]:
    """Services that run the Krellbot image (everything but the Tailscale container)."""

    return {name: svc for name, svc in _services(path).items() if name != "tailscale"}


# --- the parser itself -------------------------------------------------------


def test_parser_reads_the_block_subset_the_compose_files_use():
    text = """\
# heading comment
name: demo
services:
  web:
    image: example/web:1.2.3   # trailing comment
    command:
      - run
      - "--flag"
    environment:
      URL: "${URL:?set URL}"
      QUOTED: 'it''s'
    security_opt:
      - no-new-privileges:true
    depends_on:
      db:
        condition: service_started
    volumes:
    - data:/data
  list:
    - name: a
      value: "1"
    -
      name: b
volumes:
  data:
"""
    assert _load_yaml(text) == {
        "name": "demo",
        "services": {
            "web": {
                "image": "example/web:1.2.3",
                "command": ["run", "--flag"],
                "environment": {"URL": "${URL:?set URL}", "QUOTED": "it's"},
                "security_opt": ["no-new-privileges:true"],
                "depends_on": {"db": {"condition": "service_started"}},
                "volumes": ["data:/data"],
            },
            "list": [{"name": "a", "value": "1"}, {"name": "b"}],
        },
        "volumes": {"data": None},
    }


@pytest.mark.parametrize(
    "text",
    [
        "a: &anchor 1\nb: *anchor\n",
        "a:\n  <<: *base\n",
        "a: [1, 2]\n",
        "a: {b: 1}\n",
        "a: |\n  text\n",
        "a: >\n  text\n",
        "---\na: 1\n",
        "a: 1\na: 2\n",
        "a:\n\tb: 1\n",
        "a: 1\n   b: 2\n",
    ],
)
def test_parser_refuses_yaml_it_does_not_understand(text):
    with pytest.raises(ValueError):
        _load_yaml(text)


# --- the stacks --------------------------------------------------------------


@pytest.mark.parametrize("path", [COMPOSE, COMPOSE_SSH], ids=lambda p: p.name)
def test_no_service_publishes_or_exposes_a_port(path):
    for name, service in _services(path).items():
        assert "ports" not in service, f"{name} publishes ports"
        assert "expose" not in service, f"{name} exposes ports"


def test_workstation_shares_the_tailscale_network_namespace():
    services = _services(COMPOSE)
    workstation = services["krellbot"]
    assert workstation["network_mode"] == "service:tailscale"
    assert "networks" not in workstation
    depends = workstation.get("depends_on")
    assert isinstance(depends, dict) and "tailscale" in depends
    assert services["tailscale"].get("network_mode") in (None, "bridge"), "tailscale must not use host networking"


def test_scheduler_has_outbound_bridge_networking_and_no_listener():
    scheduler = _services(COMPOSE)["scheduler"]
    # The default bridge: outbound HTTPS for public candles, no published port,
    # and no share in the workstation's loopback.
    assert "network_mode" not in scheduler
    assert "networks" not in scheduler
    assert "ports" not in scheduler and "expose" not in scheduler
    # The image's health check probes the workstation on 127.0.0.1:8765, which
    # the scheduler does not run.
    assert scheduler["healthcheck"] == {"disable": "true"}


def test_ssh_variant_keeps_both_services_on_the_host_loopback():
    services = _services(COMPOSE_SSH)
    assert set(services) == {"krellbot", "scheduler"}
    for name, service in services.items():
        assert service["network_mode"] == "host", name
        env = _env(service)
        assert not any(key.startswith("KRELLBOT_TAILSCALE_") for key in env), name
        assert "secrets" not in service, name
    assert services["scheduler"]["healthcheck"] == {"disable": "true"}
    assert "secrets" not in _load(COMPOSE_SSH)


def test_tailscale_runs_the_pinned_official_image():
    image = _services(COMPOSE)["tailscale"]["image"]
    assert isinstance(image, str)
    assert re.fullmatch(r"tailscale/tailscale:v\d+\.\d+\.\d+", image), image


def test_tailscale_reads_the_auth_key_from_a_secret_file_once():
    compose = _load(COMPOSE)
    tailscale = _services(COMPOSE)["tailscale"]
    env = _env(tailscale)
    # containerboot reads TS_AUTHKEY; a "file:" value names a file holding the key.
    assert env["TS_AUTHKEY"] == f"file:{AUTHKEY_SECRET}"
    assert env["TS_AUTH_ONCE"] == "true"
    assert tailscale["secrets"] == ["ts_authkey"]
    assert compose["secrets"] == {"ts_authkey": {"file": "./secrets/ts_authkey"}}
    assert env["TS_STATE_DIR"] == "/var/lib/tailscale"
    assert "tailscale-state:/var/lib/tailscale" in tailscale["volumes"]
    assert env["TS_HOSTNAME"].startswith("${TS_HOSTNAME")
    assert env["TS_SERVE_CONFIG"] == "/config/tailscale-serve.json"
    assert "./tailscale-serve.json:/config/tailscale-serve.json:ro" in tailscale["volumes"]


def test_tailscale_uses_kernel_networking_so_only_serve_reaches_loopback():
    # In userspace mode tailscaled forwards tailnet connections on any port to
    # 127.0.0.1, so a peer could reach the workstation without Serve and send
    # its own Tailscale-User-Login header. Kernel mode reaches it only via Serve.
    tailscale = _services(COMPOSE)["tailscale"]
    assert _env(tailscale)["TS_USERSPACE"] == "false"
    assert tailscale["devices"] == ["/dev/net/tun:/dev/net/tun"]
    assert tailscale["cap_add"] == ["NET_ADMIN"]
    assert "privileged" not in tailscale
    assert "no-new-privileges:true" in tailscale["security_opt"]


def test_serve_config_proxies_https_only_to_the_loopback_workstation():
    serve = json.loads(SERVE.read_text(encoding="utf-8"))
    assert set(serve) <= {"TCP", "Web", "AllowFunnel"}
    assert serve["TCP"] == {"443": {"HTTPS": True}}
    assert list(serve["Web"]) == ["${TS_CERT_DOMAIN}:443"]
    handlers = serve["Web"]["${TS_CERT_DOMAIN}:443"]["Handlers"]
    assert handlers == {"/": {"Proxy": WORKSTATION_PROXY}}
    assert all(allowed is False for allowed in serve.get("AllowFunnel", {}).values())


@pytest.mark.parametrize("path", [COMPOSE, COMPOSE_SSH, SERVE, ENV_EXAMPLE, README], ids=lambda p: p.name)
def test_no_secret_values_inline(path):
    text = path.read_text(encoding="utf-8")
    for shape in _TOKEN_SHAPES:
        assert not shape.search(text), f"{path.name} holds a token-shaped string: {shape.pattern}"
    assert not re.search(r"TS_AUTHKEY\s*[:=]\s*(?!['\"]?file:)\S", text), f"{path.name} sets TS_AUTHKEY inline"


@pytest.mark.parametrize("path", [COMPOSE, COMPOSE_SSH], ids=lambda p: p.name)
def test_secret_named_settings_only_name_secret_files(path):
    for name, service in _services(path).items():
        for key, value in _env(service).items():
            if _SECRET_NAME_RE.search(key) and key != "TS_AUTH_ONCE":
                assert value == f"file:{AUTHKEY_SECRET}", f"{name}.{key} must name a secret file"


def test_env_example_holds_placeholders_with_a_comment_each():
    lines = ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
    names = []
    for i, line in enumerate(lines):
        if not line or line.startswith("#"):
            continue
        name, sep, value = line.partition("=")
        assert sep and re.fullmatch(r"[A-Z][A-Z0-9_]*", name), line
        assert i > 0 and lines[i - 1].startswith("#"), f"{name} needs a comment above it"
        assert not _SECRET_NAME_RE.search(name), f"{name} looks like a secret; use a secret file"
        names.append(name)
        if name == "KRELLBOT_TAILSCALE_ORIGIN":
            assert value == "https://krellbot.your-tailnet.ts.net"
        if name == "KRELLBOT_TAILSCALE_USER":
            assert value.endswith("@example.com")
    assert {"TS_HOSTNAME", "KRELLBOT_TAILSCALE_ORIGIN", "KRELLBOT_TAILSCALE_USER"} <= set(names)


def test_workstation_gets_both_tailscale_options_from_env():
    env = _env(_services(COMPOSE)["krellbot"])
    assert env["KRELLBOT_TAILSCALE_ORIGIN"].startswith("${KRELLBOT_TAILSCALE_ORIGIN:?")
    assert env["KRELLBOT_TAILSCALE_USER"].startswith("${KRELLBOT_TAILSCALE_USER:?")
    assert not any(key.startswith("KRELLBOT_TAILSCALE_") for key in _env(_services(COMPOSE)["scheduler"]))


@pytest.mark.parametrize("path", [COMPOSE, COMPOSE_SSH], ids=lambda p: p.name)
def test_workstation_and_scheduler_share_the_data_volume(path):
    compose = _load(path)
    # One project name, so both files use the same krellbot_data volume.
    assert compose["name"] == "krellbot"
    assert compose["volumes"].get("data", "absent") is None  # type: ignore[union-attr]
    services = _krellbot_services(path)
    assert set(services) == {"krellbot", "scheduler"}
    for name, service in services.items():
        assert "data:/data" in service["volumes"], name
        assert service["image"] == "${KRELLBOT_IMAGE:-krellbot:local}", name
    assert services["krellbot"]["build"] == {"context": "../.."}


@pytest.mark.parametrize("path", [COMPOSE, COMPOSE_SSH], ids=lambda p: p.name)
def test_scheduler_runs_the_container_loop_with_time_to_finish_a_tick(path):
    scheduler = _services(path)["scheduler"]
    assert scheduler["command"] == SCHEDULER_COMMAND
    assert container_scheduler.USAGE.startswith("usage: " + " ".join(SCHEDULER_COMMAND))
    grace = scheduler["stop_grace_period"]
    assert isinstance(grace, str) and re.fullmatch(r"\d+s", grace)
    assert int(grace[:-1]) >= 60


@pytest.mark.parametrize("path", [COMPOSE, COMPOSE_SSH], ids=lambda p: p.name)
def test_krellbot_services_are_paper_only_and_locked_down(path):
    for name, service in _krellbot_services(path).items():
        assert _env(service)["KRELLBOT_ENABLE_LIVE"] == "0", name
        assert service["read_only"] == "true", name
        assert service["tmpfs"] == ["/tmp"], name
        assert service["security_opt"] == ["no-new-privileges:true"], name
        assert service["restart"] == "unless-stopped", name
        assert "privileged" not in service and "cap_add" not in service, name


def test_nothing_in_the_stack_turns_live_on():
    for path in (COMPOSE, COMPOSE_SSH, ENV_EXAMPLE, README):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"KRELLBOT_ENABLE_LIVE\s*[:=]\s*['\"]?(1|true|yes|on)\b", text, re.IGNORECASE), path.name


def test_local_settings_and_the_auth_key_stay_out_of_git():
    patterns = GITIGNORE.read_text(encoding="utf-8").splitlines()
    assert ".env" in patterns
    assert "secrets/" in patterns
    assert "!.env.example" in patterns


def test_readme_covers_access_paper_only_and_data_ownership():
    text = README.read_text(encoding="utf-8")
    for phrase in (
        "paper",
        "docker compose up -d",
        "Log in with Tailscale",
        "read-only",
        "Settings → This computer",
        "ssh -N -L 8765:127.0.0.1:8765",
        "10001",
        "Funnel",
    ):
        assert phrase in text, phrase
