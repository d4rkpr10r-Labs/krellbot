"""The DigitalOcean recipe keeps SSH as the only open port, paper only and no secrets.

These tests read ``deploy/digitalocean/`` as text. They never call DigitalOcean,
Tailscale, Docker or the network. PyYAML is not a dependency, so a small parser
below reads the block-style subset the cloud-init file is written in (block
mappings and sequences, plain and quoted scalars, and ``|`` / ``|-`` literal
blocks), and refuses anything else rather than guess.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
RECIPE = ROOT / "deploy" / "digitalocean"
CLOUD_INIT = RECIPE / "cloud-init.yaml"
OVERRIDE = RECIPE / "compose.droplet.yaml"
README = RECIPE / "README.md"
DOCKER_DIR = ROOT / "deploy" / "docker"
COMPOSE = DOCKER_DIR / "compose.yaml"

SETUP_SCRIPT = "/usr/local/sbin/krellbot-setup"
STAGE = "/run/krellbot-setup"
STAGED_SETTINGS = f"{STAGE}/settings.env"
STAGED_AUTHKEY = f"{STAGE}/ts_authkey"
SSHD_DROP_IN = "/etc/ssh/sshd_config.d/10-krellbot.conf"
AUTO_UPGRADES = "/etc/apt/apt.conf.d/20auto-upgrades"
DOCKER_DROP_IN = "/etc/systemd/system/docker.service.d/krellbot.conf"
STACK_UNIT = "/etc/systemd/system/krellbot.service"
SRC = "/srv/krellbot/src"
DATA = "/srv/krellbot/data"
STACK_DIR = f"{SRC}/deploy/docker"
IMAGE_UID = "10001"
# Docker's apt signing key, as https://docs.docker.com/engine/install/ubuntu/ prints it.
DOCKER_KEY_FINGERPRINT = "9DC858229FC7DD38854AE2D88D81803C0EBFCD88"
DOCKER_PACKAGES = {
    "docker-ce",
    "docker-ce-cli",
    "containerd.io",
    "docker-buildx-plugin",
    "docker-compose-plugin",
}

_TOKEN_SHAPES = (
    re.compile(r"tskey-", re.IGNORECASE),  # Tailscale auth and API keys
    re.compile(r"\bdop_v1_"),  # DigitalOcean API tokens
    re.compile(r"\b(ghp|gho|ghs|github_pat|sk|xox[abp])[-_][A-Za-z0-9_-]{8,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\b[A-Fa-f0-9]{32,}\b"),
    # A long run that mixes digits and both cases looks like a token; a path does not.
    re.compile(r"(?=[A-Za-z0-9+_=-]*\d)(?=[A-Za-z0-9+_=-]*[a-z])(?=[A-Za-z0-9+_=-]*[A-Z])[A-Za-z0-9+_=-]{32,}"),
)
_UNSUPPORTED_VALUE_STARTS = ("&", "*", "!", "|", ">", "[", "{", "%", "@", "`")
_BLOCK_SENTINEL = "\x00block:"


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


def _key_column(indent: int, body: str) -> int:
    """The column where the mapping key on this line starts, after any ``- `` markers."""

    column = indent
    while body.startswith("- "):
        stripped = body[2:].lstrip(" ")
        column += len(body) - len(stripped)
        body = stripped
    return column


def _collect_blocks(text: str) -> tuple[list[tuple[int, str]], list[str]]:
    """Return the structural lines, with each literal block replaced by a sentinel value."""

    raw = text.splitlines()
    lines: list[tuple[int, str]] = []
    blocks: list[str] = []
    i = 0
    while i < len(raw):
        line = raw[i]
        if line.startswith(("---", "...", "%")):
            raise ValueError(f"unsupported YAML line: {line!r}")
        stripped = _strip_comment(line)
        if not stripped.strip():
            i += 1
            continue
        body = stripped.lstrip(" ")
        indent = len(stripped) - len(body)
        if body.startswith("\t") or "\t" in stripped[:indent]:
            raise ValueError("tabs are not allowed in YAML indentation")
        split = _split_key(body.removeprefix("- "))
        if split is None or split[1] not in ("|", "|-"):
            lines.append((indent, body))
            i += 1
            continue
        parent = _key_column(indent, body)
        chomp_strip = split[1] == "|-"
        content: list[str] = []
        i += 1
        while i < len(raw):
            nxt = raw[i]
            if nxt.strip() and len(nxt) - len(nxt.lstrip(" ")) <= parent:
                break
            if "\t" in nxt[: len(nxt) - len(nxt.lstrip(" \t"))]:
                raise ValueError("tabs are not allowed in YAML indentation")
            content.append(nxt)
            i += 1
        filled = [c for c in content if c.strip()]
        if not filled:
            raise ValueError(f"empty literal block after {body!r}")
        block_indent = min(len(c) - len(c.lstrip(" ")) for c in filled)
        first_indent = len(filled[0]) - len(filled[0].lstrip(" "))
        if first_indent != block_indent:
            raise ValueError(f"literal block after {body!r} starts deeper than it continues")
        while content and not content[-1].strip():
            content.pop()
        value = "\n".join(c[block_indent:] for c in content)
        blocks.append(value if chomp_strip else value + "\n")
        lines.append((indent, body[: len(body) - len(split[1])] + f"{_BLOCK_SENTINEL}{len(blocks) - 1}"))
    return lines, blocks


def _load_yaml(text: str) -> object:
    """Parse the block subset; every scalar stays a string (``true`` is ``"true"``)."""

    lines, blocks = _collect_blocks(text)
    if not lines:
        return None

    def scalar(token: str) -> str | None:
        if token.startswith(_BLOCK_SENTINEL):
            return blocks[int(token[len(_BLOCK_SENTINEL) :])]
        if token in ("", "~", "null"):
            return None
        if token.startswith('"'):
            if len(token) < 2 or not token.endswith('"'):
                raise ValueError(f"unsupported YAML scalar: {token!r}")
            return json.loads(token)
        if token.startswith("'"):
            if len(token) < 2 or not token.endswith("'"):
                raise ValueError(f"unsupported YAML scalar: {token!r}")
            return token[1:-1].replace("''", "'")
        if token.startswith(_UNSUPPORTED_VALUE_STARTS) or token.startswith(("<<", "? ", "- ")):
            raise ValueError(f"unsupported YAML value: {token!r}")
        return token

    def block(i: int, indent: int) -> tuple[object, int]:
        if lines[i][1] == "-" or lines[i][1].startswith("- "):
            return sequence(i, indent)
        return mapping(i, indent)

    def nested(i: int, indent: int) -> tuple[object, int]:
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
                value, i = scalar(rest), i + 1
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
            key_value = scalar(key)
            if not isinstance(key_value, str) or key_value in out:
                raise ValueError(f"bad or duplicate key: {key!r}")
            if rest:
                value, i = scalar(rest), i + 1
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


# --- the parser itself -------------------------------------------------------


def test_parser_reads_the_block_subset_and_literal_blocks():
    text = """\
#cloud-config
# a comment
write_files:
  - path: /etc/example.conf   # trailing comment
    permissions: "0600"
    content: |
      # this line is content, not a comment
      first: line

        indented line
  - path: /run/x
    content: |-
      no trailing newline
runcmd:
  - echo one
  - 'echo two'
flag: false
"""
    assert _load_yaml(text) == {
        "write_files": [
            {
                "path": "/etc/example.conf",
                "permissions": "0600",
                "content": "# this line is content, not a comment\nfirst: line\n\n  indented line\n",
            },
            {"path": "/run/x", "content": "no trailing newline"},
        ],
        "runcmd": ["echo one", "echo two"],
        "flag": "false",
    }


@pytest.mark.parametrize(
    "text",
    [
        "a: &anchor 1\nb: *anchor\n",
        "a: [1, 2]\n",
        "a: {b: 1}\n",
        "a: >\n  folded\n",
        "a: |+\n  kept\n",
        "a: |2\n  indented\n",
        "a: !!str 1\n",
        "---\na: 1\n",
        "a: 1\na: 2\n",
        "a:\n\t- tab\n",
        "a: |\n      deeper first\n    then shallower\n",
    ],
)
def test_parser_refuses_yaml_it_does_not_understand(text):
    with pytest.raises(ValueError):
        _load_yaml(text)


# --- helpers -----------------------------------------------------------------


def _cloud_config() -> dict[str, object]:
    assert CLOUD_INIT.is_file(), f"{CLOUD_INIT.relative_to(ROOT)} is missing"
    data = _load_yaml(CLOUD_INIT.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _write_files() -> dict[str, dict[str, object]]:
    entries = _cloud_config().get("write_files")
    assert isinstance(entries, list) and entries
    out: dict[str, dict[str, object]] = {}
    for entry in entries:
        assert isinstance(entry, dict)
        path = entry.get("path")
        assert isinstance(path, str) and path not in out
        out[path] = entry
    return out


def _file_content(path: str) -> str:
    entry = _write_files().get(path)
    assert entry is not None, f"cloud-init writes no {path}"
    content = entry.get("content")
    assert isinstance(content, str)
    return content


def _code_lines(script: str) -> list[str]:
    """Shell lines without comments, with ``\\`` continuations joined."""

    joined = re.sub(r"\\\n\s*", " ", script)
    out = []
    for line in joined.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            out.append(stripped)
    return out


def _script() -> str:
    return _file_content(SETUP_SCRIPT)


def _runcmd() -> list[str]:
    commands = _cloud_config().get("runcmd")
    assert isinstance(commands, list) and commands
    assert all(isinstance(c, str) for c in commands), "write each runcmd step as one string"
    return commands  # type: ignore[return-value]


def _all_commands() -> list[str]:
    return [c.strip() for c in _runcmd()] + _code_lines(_script())


def _settings() -> dict[str, str]:
    out: dict[str, str] = {}
    for line in _file_content(STAGED_SETTINGS).splitlines():
        if line.strip() and not line.startswith("#"):
            key, sep, value = line.partition("=")
            assert sep, f"settings line without '=': {line!r}"
            out[key] = value
    return out


def _script_assignment(name: str) -> str:
    match = re.search(rf"^{name}=(.*)$", _script(), re.MULTILINE)
    assert match, f"the setup script never sets {name}"
    return match.group(1).strip().strip("'\"")


def _override_services() -> dict[str, dict[str, object]]:
    assert OVERRIDE.is_file(), f"{OVERRIDE.relative_to(ROOT)} is missing"
    data = _load_yaml(OVERRIDE.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    assert set(data) == {"services"}, "the droplet override changes services only"
    services = data["services"]
    assert isinstance(services, dict)
    return services  # type: ignore[return-value]


def _recipe_texts() -> dict[str, str]:
    paths = (CLOUD_INIT, OVERRIDE, README)
    for path in paths:
        assert path.is_file(), f"{path.relative_to(ROOT)} is missing"
    return {path.name: path.read_text(encoding="utf-8") for path in paths}


# --- the cloud-init file -----------------------------------------------------


def test_cloud_init_is_a_cloud_config_file():
    first_line = CLOUD_INIT.read_text(encoding="utf-8").splitlines()[0] if CLOUD_INIT.is_file() else ""
    assert first_line == "#cloud-config"
    assert set(_cloud_config()) >= {"write_files", "users", "ssh_pwauth", "packages", "runcmd"}


def test_firewall_denies_all_inbound_and_allows_only_ssh():
    runcmd = [c.strip() for c in _runcmd()]
    for step in ("ufw default deny incoming", "ufw allow OpenSSH", "ufw --force enable"):
        assert step in runcmd, f"runcmd lacks {step!r}"
    assert runcmd.index("ufw default deny incoming") < runcmd.index("ufw --force enable")
    assert runcmd.index("ufw allow OpenSSH") < runcmd.index("ufw --force enable")

    ufw = [c for c in _all_commands() if c.startswith("ufw ")]
    assert ufw == [c for c in runcmd if c.startswith("ufw ")], "only runcmd configures ufw"
    allowed = [c.split()[2:] for c in ufw if c.split()[1] in ("allow", "limit")]
    assert allowed and all(rule in (["OpenSSH"], ["22"], ["22/tcp"]) for rule in allowed), allowed
    assert not any(c.split()[1] in ("route", "disable") for c in ufw)
    assert not any("allow incoming" in c or "allow routed" in c for c in ufw)

    text = CLOUD_INIT.read_text(encoding="utf-8")
    assert not re.search(r"ufw\s+(?:--\S+\s+)*(?:allow|limit)\s+(?!OpenSSH\b|22\b)", text)
    assert re.search(r"#.*Tailscale needs no\s+(?:#\s*)?inbound port", text), (
        "say next to the firewall why Tailscale needs no inbound port"
    )


def test_password_ssh_login_is_off():
    config = _cloud_config()
    assert config["ssh_pwauth"] == "false"
    assert "chpasswd" not in config and "password" not in config

    drop_in = _file_content(SSHD_DROP_IN).splitlines()
    assert "PasswordAuthentication no" in drop_in
    assert "KbdInteractiveAuthentication no" in drop_in
    # sshd takes the first value it reads; this file sorts before cloud-init's own.
    assert Path(SSHD_DROP_IN).name < "50-cloud-init.conf"
    assert not re.search(r"PasswordAuthentication\s+yes", CLOUD_INIT.read_text(encoding="utf-8"))


def test_admin_user_is_not_root_has_no_password_and_gets_the_droplet_ssh_keys():
    users = _cloud_config()["users"]
    assert isinstance(users, list) and len(users) == 1
    admin = users[0]
    assert isinstance(admin, dict)
    assert admin["name"] not in ("root", "default")
    assert admin.get("lock_passwd") == "true"
    assert not {"passwd", "plain_text_passwd", "hashed_passwd"} & set(admin)
    assert "sudo" in str(admin.get("groups", "")).split(",")
    assert _script_assignment("ADMIN") == admin["name"]

    script = _script()
    assert "/root/.ssh/authorized_keys" in script, "copy the keys DigitalOcean adds for root"
    assert "PermitRootLogin no" in script


def test_cloud_init_holds_placeholders_and_no_secret_values():
    authkey = _write_files()[STAGED_AUTHKEY]
    assert str(authkey["content"]).strip() == "REPLACE-WITH-A-ONE-OFF-TAILSCALE-AUTH-KEY"

    settings = _settings()
    assert set(settings) == {"KRELLBOT_TAG", "TS_HOSTNAME", "KRELLBOT_TAILSCALE_ORIGIN", "KRELLBOT_TAILSCALE_USER"}
    assert "REPLACE-WITH" in settings["KRELLBOT_TAILSCALE_ORIGIN"]
    assert settings["KRELLBOT_TAILSCALE_USER"].startswith("REPLACE-WITH")
    assert re.fullmatch(r"[a-z0-9-]+", settings["TS_HOSTNAME"])

    for name, text in _recipe_texts().items():
        without_docker_key = text.replace(DOCKER_KEY_FINGERPRINT, "")
        for shape in _TOKEN_SHAPES:
            match = shape.search(without_docker_key)
            assert match is None, f"{name} holds a token-shaped string: {match.group(0)!r}"
    assert "TS_AUTHKEY" not in CLOUD_INIT.read_text(encoding="utf-8")
    assert "DIGITALOCEAN_TOKEN" not in CLOUD_INIT.read_text(encoding="utf-8")


def test_release_is_a_pinned_tag_placeholder_not_a_branch():
    tag = _settings()["KRELLBOT_TAG"]
    assert re.fullmatch(r"vX\.Y\.Z|v\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?", tag), tag

    script = _script()
    code = "\n".join(_code_lines(script))
    assert 'checkout --quiet "refs/tags/$tag"' in code, "check out the tag ref, which a branch name can't satisfy"
    assert not re.search(r"\b(main|master|develop|trunk|HEAD)\b", code)
    assert "--branch" not in code and "--single-branch" not in code

    # The script refuses anything but a release tag, the placeholder included.
    tag_re = re.compile(_script_assignment("TAG_RE"))
    assert "[[ $tag =~ $TAG_RE ]] || fail" in code
    for good in ("v1.0.0", "v0.9.8", "v2.10.3-rc.1"):
        assert tag_re.search(good), good
    for bad in ("vX.Y.Z", "main", "v1.0", "1.0.0", "v1.0.0 ; rm -rf /", "origin/main", ""):
        assert not tag_re.search(bad), bad


def test_stack_is_the_compose_file_from_deploy_docker():
    assert COMPOSE.is_file(), "the recipe starts deploy/docker/compose.yaml from M40.3"
    unit = _file_content(STACK_UNIT).splitlines()
    assert f"WorkingDirectory={STACK_DIR}" in unit
    assert "ExecStart=/usr/bin/docker compose up -d" in unit
    assert "ExecStop=/usr/bin/docker compose stop" in unit
    assert "Requires=docker.service" in unit and "WantedBy=multi-user.target" in unit

    commands = _all_commands()
    compose_calls = [c for c in commands if "docker compose" in c]
    assert compose_calls, "the setup builds the stack"
    assert not any(re.search(r"\s(-f|--file)\s", c) for c in compose_calls), "use compose.yaml and its override"
    assert _script_assignment("SRC") == SRC
    assert 'stack="$SRC/deploy/docker"' in commands
    assert 'cd "$stack"' in commands and "docker compose build" in commands
    assert "systemctl enable --now krellbot.service" in commands

    # The override that keeps the data in /srv/krellbot/data is linked in next to compose.yaml.
    link = 'ln -s ../digitalocean/compose.droplet.yaml "$stack/compose.override.yaml"'
    assert link in commands
    assert (DOCKER_DIR / "../digitalocean/compose.droplet.yaml").resolve() == OVERRIDE.resolve()


def test_unattended_security_upgrades_are_on():
    packages = _cloud_config()["packages"]
    assert isinstance(packages, list) and "unattended-upgrades" in packages
    lines = _file_content(AUTO_UPGRADES).splitlines()
    assert 'APT::Periodic::Update-Package-Lists "1";' in lines
    assert 'APT::Periodic::Unattended-Upgrade "1";' in lines
    # Written after cloud-init installs packages, so a package script can't replace it.
    assert _write_files()[AUTO_UPGRADES].get("defer") == "true"


def test_tailscale_auth_key_is_written_with_mode_0600_and_its_staging_copy_removed():
    for path in (STAGED_AUTHKEY, STAGED_SETTINGS):
        entry = _write_files()[path]
        assert entry.get("permissions") == "0600" and entry.get("owner") == "root:root"
        assert entry.get("defer") is None
    assert _script_assignment("STAGE") == STAGE

    commands = _all_commands()
    assert 'install -d -m 0700 -o "$ADMIN" -g "$ADMIN" "$stack/secrets"' in commands
    assert 'install -m 0600 -o "$ADMIN" -g "$ADMIN" "$STAGE/ts_authkey" "$stack/secrets/ts_authkey"' in commands
    assert any(re.fullmatch(r'install -m 0600 .*"\$stack/\.env"', c) for c in commands)
    assert "trap 'rm -rf \"$STAGE\"' EXIT" in commands, "delete the staging copy however setup ends"
    assert not any(re.match(r"umask\s+0?0?77", c) for c in commands), (
        "a 077 umask would make the cloned sources unreadable to the image's user"
    )


def test_nothing_publishes_a_port_passes_host_or_turns_on_live():
    for name, text in _recipe_texts().items():
        assert not re.search(r"^\s*ports\s*:", text, re.MULTILINE), name
        assert "--host" not in text, name
        assert "--publish" not in text and not re.search(r"docker run\b[^\n]*\s-p\s", text), name
        assert "0.0.0.0" not in text, name
        assert not re.search(r"ENABLE_LIVE\s*[=:]\s*[\"']?(1|true|yes|on)\b", text, re.IGNORECASE), name
        assert "funnel on" not in text.lower() and "tailscale funnel " not in text.lower(), name
    for path in (CLOUD_INIT, OVERRIDE):
        assert "ENABLE_LIVE" not in path.read_text(encoding="utf-8"), "keep the image's own 0"


def test_cloud_init_installs_nothing_that_listens():
    packages = _cloud_config()["packages"]
    assert set(packages) <= {"ca-certificates", "curl", "git", "gnupg", "ufw", "unattended-upgrades"}  # type: ignore[arg-type]
    installs = [c for c in _all_commands() if "apt-get install" in c]
    assert len(installs) == 1
    assert set(installs[0].split()) & DOCKER_PACKAGES == DOCKER_PACKAGES
    assert set(installs[0].split()) - DOCKER_PACKAGES <= {"DEBIAN_FRONTEND=noninteractive", "apt-get", "install", "-y"}


def test_docker_comes_from_dockers_apt_repository_with_a_pinned_key():
    assert _script_assignment("DOCKER_KEY_FINGERPRINT") == DOCKER_KEY_FINGERPRINT
    code = "\n".join(_code_lines(_script()))
    assert "curl -fsSL https://download.docker.com/linux/ubuntu/gpg" in code
    assert '[ "$fingerprints" = "$DOCKER_KEY_FINGERPRINT" ]' in code
    assert "signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu" in code
    assert "get.docker.com" not in code
    assert not re.search(r"\|\s*(sudo\s+)?(ba)?sh\b", code), "never pipe a download into a shell"


def test_data_folder_is_owned_by_the_image_user_with_mode_0700():
    assert _script_assignment("DATA") == DATA
    commands = _all_commands()
    assert f'chown {IMAGE_UID}:{IMAGE_UID} "$DATA"' in commands
    assert 'chmod 0700 "$DATA"' in commands
    assert "/dev/disk/by-id/scsi-0DO_Volume_" in _script(), "use a DigitalOcean volume when one is attached"

    services = _override_services()
    assert set(services) == {"krellbot", "scheduler"}
    for name, service in services.items():
        assert set(service) == {"volumes"}, f"the override changes only {name}'s data mount"
        assert service["volumes"] == [
            {
                "type": "bind",
                "source": DATA,
                "target": "/data",
                "bind": {"create_host_path": "false"},
            }
        ]


def test_docker_waits_for_the_data_folder_and_containers_cannot_read_user_data():
    lines = _file_content(DOCKER_DROP_IN).splitlines()
    assert f"RequiresMountsFor={DATA}" in lines
    exec_post = [line for line in lines if line.startswith("ExecStartPost=")]
    assert len(exec_post) == 1 and exec_post[0].startswith("ExecStartPost=-")
    assert "DOCKER-USER -d 169.254.169.254/32 -j REJECT" in exec_post[0]


def test_setup_script_is_valid_bash_that_stops_on_errors():
    script = _script()
    assert script.startswith("#!/bin/bash\n")
    assert "set -euo pipefail" in _code_lines(script)
    assert _write_files()[SETUP_SCRIPT].get("permissions") == "0700"
    assert _runcmd()[-1].strip() == SETUP_SCRIPT
    bash = shutil.which("bash")
    if sys.platform == "win32" or bash is None:
        pytest.skip("needs a POSIX bash")
    result = subprocess.run([bash, "-n"], input=script, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_user_data_warning_is_plain_in_the_file_and_the_readme():
    for name, text in (("cloud-init.yaml", CLOUD_INIT), ("README.md", README)):
        assert text.is_file(), f"{name} is missing"
        words = " ".join(text.read_text(encoding="utf-8").split()).lower()
        for needed in (
            "169.254.169.254",
            "metadata service",
            "one-off",
            "pre-approved",
            "expir",
            "tagged",
            "ephemeral",
        ):
            assert needed in words, f"{name} doesn't say {needed!r}"


# --- the README --------------------------------------------------------------


def test_readme_walks_through_the_recipe():
    text = README.read_text(encoding="utf-8") if README.is_file() else ""
    words = " ".join(text.split())
    for needed in (
        "Ubuntu 24.04",
        "2 GB",
        "User data",
        "doctl compute droplet create",
        "--user-data-file cloud-init.yaml",
        "--image ubuntu-24-04-x64",
        "snapshot",
        "docker compose ps",
        "docker compose logs",
        ".ts.net",
        "git checkout",
        "docker compose build",
        "docker compose up -d",
        "compose.ssh.yaml -f compose.override.yaml",
        "../docker/README.md",
        "Revoke",
        "Destroy",
        "check DigitalOcean's pricing",
        "paper",
        "read-only",
        "Funnel",
    ):
        assert needed.lower() in words.lower(), f"README doesn't cover {needed!r}"
    assert not re.search(r"\$\s?\d", text), "no prices that go stale"
    assert re.search(r"[Nn]ever\b[^.]*Funnel", words), "say never Funnel"
