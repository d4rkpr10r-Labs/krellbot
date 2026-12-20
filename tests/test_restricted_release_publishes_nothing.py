"""The restricted release channel builds and signs but publishes nothing.

A restricted run creates no GitHub release, pushes no tag, uploads no
installer manifest and pushes no image. It does not deliver archives as
workflow artifacts either: a public repository's artifacts are readable by
anyone with read access. The owner hands its archives to named testers.

These tests read ``release-frozen.yml`` and work out from its ``if:``
conditions which jobs and steps a run takes. Nothing runs against GitHub.
"""

from __future__ import annotations

import os
import re
import subprocess

import pytest

from tests.test_release_publishes_checksums import (
    bash,
    jobs,
    keys,
    mutate,
    run_publish_step,
    simulate,
    step_named,
    steps,
    workflow_text,
)

RELEASE_VARIABLES = {"KRELLBOT_SIGN_RELEASE": "true", "KRELLBOT_RELEASE_BASE_URL": "https://example.invalid/"}
DISPATCH = {"event": "workflow_dispatch", "ref": "refs/heads/release/1.0"}
TAG_PUSH = {"event": "push", "ref": "refs/tags/v1.0.0-rc.1"}
RESTRICTED_RUNS = {
    "dispatch with the restricted input": {
        **DISPATCH,
        "inputs": {"release_channel": "restricted", "sign_release": True},
    },
    "restricted variable over a prerelease dispatch": {
        **DISPATCH,
        "inputs": {"release_channel": "prerelease", "sign_release": True},
        "variables": {"KRELLBOT_RELEASE_CHANNEL": "restricted"},
    },
    "tag push with the restricted variable": {
        **TAG_PUSH,
        "variables": {"KRELLBOT_RELEASE_CHANNEL": "restricted", **RELEASE_VARIABLES},
    },
    "tag push with the variable spelled Restricted": {
        **TAG_PUSH,
        "variables": {"KRELLBOT_RELEASE_CHANNEL": "Restricted", **RELEASE_VARIABLES},
    },
}
PRERELEASE_TAG_PUSH = {**TAG_PUSH, "variables": RELEASE_VARIABLES}

_PUBLISHING_ACTION = re.compile(
    r"(?:softprops/action-gh-release|ncipollo/release-action|actions/(?:create-release|upload-release-asset"
    r"|upload-pages-artifact|deploy-pages)|docker/(?:build-push|login)-action|redhat-actions/push-to-registry)@"
)
_TAG_OR_IMAGE_PUSH = re.compile(r"\bgit (?:push|tag)\b|\b(?:docker|podman|oras) push\b|\bbuildx\b[^\n]*--push\b")
_RELEASE_COMMAND = re.compile(r"\bgh release\b|\bgh api\b[^\n]*(?:-X|--method) ?(?:POST|PUT|PATCH)\b")
# Paths through which an artifact upload would deliver archives or installer manifests.
_DELIVERED = re.compile(r"\.zip\b|manifest|signing-status|artifacts/")


def publishing(step: dict[str, str]) -> list[str]:
    """Why ``step`` would publish something, if it would."""

    uses = step.get("uses", "")
    reasons = [f"uses {uses}"] if _PUBLISHING_ACTION.match(uses) else []
    if uses.startswith("actions/upload-artifact@") and _DELIVERED.search(keys(step.get("with", ""), 0).get("path", "")):
        reasons.append("uploads archives or manifests as a workflow artifact")
    script = step.get("run", "")
    return reasons + [
        f"runs {match[0]!r}" for pattern in (_TAG_OR_IMAGE_PUSH, _RELEASE_COMMAND) for match in pattern.finditer(script)
    ]


def published_by(text: str, run: dict) -> list[str]:
    """Everything a run of the workflow in ``text`` would publish."""

    taken = simulate(text, **run)
    found = ["the publish job runs"] if "publish" in taken else []
    for job, legs in taken.items():
        for leg, run_steps in legs:
            where = f"{job} {leg.get('platform_tag', '')}".strip()
            found += [
                f"{where}: {step.get('name') or step['uses']}: {why}" for step in run_steps for why in publishing(step)
            ]
    return found


@pytest.mark.parametrize("run", RESTRICTED_RUNS.values(), ids=RESTRICTED_RUNS.keys())
def test_restricted_run_publishes_nothing(run) -> None:
    assert published_by(workflow_text(), run) == []


@pytest.mark.parametrize("run", RESTRICTED_RUNS.values(), ids=RESTRICTED_RUNS.keys())
def test_restricted_run_still_builds_verifies_and_signs_every_platform(run) -> None:
    built = {
        leg["platform_tag"]: {step.get("name") for step in run_steps}
        for leg, run_steps in simulate(workflow_text(), **run)["build"]
    }
    assert set(built) == {"linux", "macos", "windows"}
    for names in built.values():
        assert {
            "Build frozen one-dir binary",
            "Build immutable archive and manifest",
            "Write signing status marker",
        } <= names
    assert "Sign macOS Developer ID Application, notarize, and staple" in built["macos"]
    assert "Sign Windows Authenticode" in built["windows"]
    assert "Record Linux checksum-pinned signing policy" in built["linux"]


def test_a_prerelease_tag_push_still_publishes() -> None:
    """Control: the same reading of the workflow finds a normal run's publishing."""

    published = published_by(workflow_text(), PRERELEASE_TAG_PUSH)
    assert "the publish job runs" in published
    assert sum("Upload archive and manifest: uploads archives" in item for item in published) == 3
    assert any(item.startswith("publish: Upload zips to the tag release: runs 'gh release'") for item in published)


def test_an_unknown_channel_publishes_nothing_and_fails_the_build_first() -> None:
    typo = {**PRERELEASE_TAG_PUSH, "variables": {**RELEASE_VARIABLES, "KRELLBOT_RELEASE_CHANNEL": "restrcited"}}
    assert published_by(workflow_text(), typo) == []

    resolve = step_named(workflow_text(), "build", "Resolve the release channel")
    assert steps(jobs(workflow_text())["build"])[0] == resolve, "the channel is checked before anything is built"
    accepted = {
        channel: subprocess.run(
            [bash(), "-c", resolve["run"]],
            env={**os.environ, "RELEASE_CHANNEL": channel},
            capture_output=True,
            check=False,
            timeout=30,
        ).returncode
        == 0
        for channel in ("prerelease", "ga", "restricted", "restrcited", "GA", "")
    }
    assert accepted == {"prerelease": True, "ga": True, "restricted": True, "restrcited": False, "GA": False, "": False}


@pytest.mark.parametrize("channel", ["restricted", "restrcited"])
def test_the_publish_step_itself_refuses_a_channel_that_publishes_nothing(tmp_path, channel) -> None:
    result, calls = run_publish_step(tmp_path, channel=channel, signed=True)
    assert result.returncode != 0 and f"Release channel '{channel}' publishes nothing" in result.stdout
    assert calls == []


def _pushes(text: str) -> list[str]:
    """Steps that push a tag or an image or use a publishing action, in any run."""

    return [
        f"{job}: {step.get('name') or step['uses']}"
        for job, body in jobs(text).items()
        for step in steps(body)
        if _TAG_OR_IMAGE_PUSH.search(step.get("run", "")) or _PUBLISHING_ACTION.match(step.get("uses", ""))
    ]


def _insert_step(text: str, step: str) -> str:
    anchor = "      - name: Upload archive and manifest\n"
    return mutate(text, anchor, f"      - name: {step}\n\n{anchor}")


def test_no_release_workflow_step_pushes_a_tag_or_an_image() -> None:
    assert _pushes(workflow_text()) == []
    image = _insert_step(workflow_text(), "Push the image\n        run: docker push ghcr.io/example/krellbot:rc")
    assert _pushes(image) == ["build: Push the image"]


# ---------------------------------------------------------------------------
# Each guard is load-bearing: without it a restricted run would publish
# ---------------------------------------------------------------------------


def test_archive_artifacts_without_the_channel_guard_are_caught() -> None:
    text = mutate(
        workflow_text(), "\n          && (env.RELEASE_CHANNEL == 'prerelease' || env.RELEASE_CHANNEL == 'ga')", ""
    )
    published = published_by(text, RESTRICTED_RUNS["dispatch with the restricted input"])
    assert len(published) == 3 and all("Upload archive and manifest" in item for item in published), published


def test_a_publish_job_without_the_channel_guard_is_caught() -> None:
    guard = " && contains(fromJSON('[\"prerelease\", \"ga\"]'), vars.KRELLBOT_RELEASE_CHANNEL || 'prerelease')"
    published = published_by(
        mutate(workflow_text(), guard, ""), RESTRICTED_RUNS["tag push with the restricted variable"]
    )
    assert "the publish job runs" in published


def test_a_dispatch_input_overriding_the_restricted_variable_is_caught() -> None:
    text = mutate(workflow_text(), "vars.KRELLBOT_RELEASE_CHANNEL == 'restricted' && 'restricted' || ", "")
    published = published_by(text, RESTRICTED_RUNS["restricted variable over a prerelease dispatch"])
    assert len(published) == 3 and all("Upload archive and manifest" in item for item in published), published


def test_a_tag_push_step_is_caught() -> None:
    text = _insert_step(workflow_text(), "Tag the candidate\n        run: git push origin --tags")
    published = published_by(text, RESTRICTED_RUNS["dispatch with the restricted input"])
    assert published == [f"build {leg}: Tag the candidate: runs 'git push'" for leg in ("macos", "linux", "windows")]
