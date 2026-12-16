"""Immutable local research proposals. No command dispatcher consumes this directory."""

from __future__ import annotations

import json
import os
import re
import stat
import tempfile

from krellbot.application import experiment_verifier, forecasts, global_loss, watchlist, workstation_research
from krellbot.execution import family_risk
from krellbot.research import experiment_manifest as manifest
from krellbot.run.lock import TickLock
from krellbot.storage.read_only import read_sqlite_snapshot

MAX_PROPOSALS = 256
MAX_PROPOSAL_BYTES = 256 * 1024 * 1024
_DIRECTORY = "workstation-drafts-v1"


class ProposalStoreFull(ValueError):
    """A distinct proposal would exceed the local review budget."""


def _directory(home):
    root = home / _DIRECTORY
    if root.is_symlink() or root.resolve().parent != home.resolve():
        raise ValueError
    return root


def _watch(item):
    watchlist._identity(item)
    fields = {"provider", "market_id"}
    if item["action"] == "remove" and set(item) == fields | {"action"}:
        return
    proposed = {k: v for k, v in item.items() if k != "action"}
    if item["action"] != "save" or "saved_at_ms" in item or not watchlist._valid({**proposed, "saved_at_ms": 1}):
        raise ValueError


def _risk(home, payload):
    policy = payload["policy"]
    if payload["section"] == "loss":
        global_loss._validate(policy)
        current = global_loss._policy(home)["revision"]
    elif payload["section"] == "families":
        if set(policy) != {"revision", "limits"} or type(policy["revision"]) is not int:
            raise ValueError
        family_risk._validate(policy["limits"])
        current = read_sqlite_snapshot(home / "ops.sqlite", family_risk.policy, missing=(0, []))[0]
    else:
        raise ValueError
    return current == policy["revision"]


def _focus(home, tool_name, request):
    if tool_name == "why_different":
        if set(request) - {"index"} != {"venue", "pair"}:
            raise ValueError
        report = workstation_research.diagnosis(home, **request)
        if not report.get("bars"):
            raise ValueError
        index = report["comparison"]["page"]["start"]
        target = {"venue": report["venue"], "pair": report["pair"]}
    elif tool_name == "event_why_different":
        report = workstation_research.event_diagnosis(home, **request)
        focus = report["first_difference"]
        if not focus:
            raise ValueError
        index = focus["index"]
        target = {
            "recording_sha256": request["recording_sha256"],
            "scenario_sha256": request["comparison"]["scenario_sha256"],
        }
    else:
        raise ValueError
    return {
        "tool_name": tool_name,
        "index": index,
        **target,
        "evidence_sha256": manifest.digest(report),
        "request_sha256": manifest.digest(request),
    }


def _view(home, kind, payload, now, data=None):
    if data is not None and kind != "experiment":
        raise ValueError
    if kind == "watchlist":
        _watch(payload)
        return dict(payload)
    if kind == "forecast":
        if not forecasts._valid(payload, payload["as_of_ms"]):
            raise ValueError
        fields = ("provider", "market_id", "horizon", "probability_yes", "as_of_ms", "expires_at_ms", "skip_reason")
        return {**{k: payload[k] for k in fields if k in payload}, "expired": now >= payload["expires_at_ms"]}
    if kind == "paper_risk" and set(payload) == {"section", "policy"}:
        return {**payload, **({} if _risk(home, payload) else {"stale": True})}
    if kind == "experiment":
        return workstation_research.experiment_report(home, payload, data)
    if kind == "why_different":
        allowed = {"index", "tool_name", "evidence_sha256", "request_sha256"}
        if payload["tool_name"] == "why_different":
            allowed.update(("venue", "pair"))
            if payload["venue"] not in ("kraken", "coinbase") or not re.fullmatch("[A-Z0-9-]{1,32}", payload["pair"]):
                raise ValueError
        elif payload["tool_name"] == "event_why_different":
            allowed.update(("recording_sha256", "scenario_sha256"))
        else:
            raise ValueError
        if (
            set(payload) != allowed
            or type(payload["index"]) is not int
            or payload["index"] < 0
            or any(not re.fullmatch("[a-f0-9]{64}", payload[k]) for k in allowed if k.endswith("_sha256"))
        ):
            raise ValueError
        return dict(payload)
    raise ValueError


def _result(kind, ref, proposal):
    return {"kind": kind, "draft_id": ref, "state": "draft", "runnable": False, "proposal": proposal}


def save(home, kind, params, now):
    if kind == "forecast":
        payload = params["declaration"]
        if not forecasts._valid(payload, now):
            raise ValueError
    elif kind == "experiment":
        payload = experiment_verifier.record(home, **params)
    elif kind == "why_different":
        payload = _focus(home, **params)
    else:
        payload = params
    proposal = _view(home, kind, payload, now)
    if proposal.get("stale"):
        raise ValueError
    record = {"version": 1, "kind": kind, "payload": payload}
    raw = manifest.canonical(record)
    if len(raw) > manifest.MAX_BYTES:
        raise ValueError
    ref = manifest.digest(record)
    root = _directory(home)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TickLock(home, _DIRECTORY) as held:
        if not held:
            raise OSError("Proposal store busy")
        target = root / (ref + ".json")
        if target.is_symlink():
            raise ValueError
        if target.exists():
            info = target.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size != len(raw) or target.read_bytes() != raw:
                raise ValueError
            return _result(kind, ref, proposal)

        total = len(raw)
        if total > MAX_PROPOSAL_BYTES:
            raise ProposalStoreFull
        with os.scandir(root) as entries:
            for count, entry in enumerate(entries, 1):
                if count >= MAX_PROPOSALS:
                    raise ProposalStoreFull
                if not entry.is_file(follow_symlinks=False):
                    raise ValueError
                total += entry.stat(follow_symlinks=False).st_size
                if total > MAX_PROPOSAL_BYTES:
                    raise ProposalStoreFull
        # A terminated writer may leave scratch files. Keep them outside the admission scan.
        if root.stat().st_dev != root.parent.stat().st_dev:
            raise OSError("Proposal staging requires the same filesystem")
        with tempfile.TemporaryDirectory(dir=root.parent, prefix=".proposal-stage-") as tmp:
            with tempfile.NamedTemporaryFile(dir=tmp, delete=False) as handle:
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(handle.name, target)
    return _result(kind, ref, proposal)


def inspect(home, now, reader, draft_id, data=None):
    if not re.fullmatch("[a-f0-9]{64}", draft_id):
        raise ValueError
    path = _directory(home) / (draft_id + ".json")
    if path.is_symlink():
        raise ValueError
    raw = reader(path, manifest.MAX_BYTES)
    if not raw:
        raise ValueError
    body = json.loads(raw)
    if (
        type(body) is not dict
        or set(body) != {"version", "kind", "payload"}
        or type(body["version"]) is not int
        or body["version"] != 1
        or manifest.digest(body) != draft_id
        or manifest.canonical(body) != raw
    ):
        raise ValueError
    return _result(body["kind"], draft_id, _view(home, body["kind"], body["payload"], now, data))
