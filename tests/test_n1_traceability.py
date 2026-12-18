"""Guard the owner's original plan and the open acceptance ledger."""

import hashlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
N1 = ROOT / "docs/n1"


def test_original_plan_and_backlog_coverage():
    raw = (N1 / "PLAN.md").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == "06d7deefeb5ed16d22c5e97a091f34759f8969c777ce6b6f678b55177de16913"
    plan = raw.decode()
    trace = (N1 / "TRACEABILITY.md").read_text(encoding="utf-8")
    backlog = re.findall(r"^\| ([A-Z]-\d\d[a-z]?) \|", plan, re.MULTILINE)
    assert len(backlog) == len(set(backlog)) == 107
    assert re.findall(r"^\| ([A-Z]-\d\d[a-z]?) \|", trace, re.MULTILINE) == backlog
    dimensions = plan.split("## Appendix A:")[1].split("## Appendix B:")[0]
    rows = [row.split(" | ")[0][2:] for row in dimensions.splitlines() if row.startswith("| ")][2:]
    assert len(rows) == 13
    for name in rows:
        assert f"| {name} |" in trace
    for item in ["0A", "0B", "1A", "1B", "1C", "2A", "2B", "2C", "3"]:
        assert f"| {item} |" in trace
    for file in ("DEFERRED.md", "STATUS.md"):
        assert (N1 / file).is_file()
    assert "docs/n1/PLAN.md" in (ROOT / "AGENTS.md").read_text(encoding="utf-8")


def test_each_default_has_an_architecture_decision():
    defaults = (N1 / "PLAN.md").read_text(encoding="utf-8").split("## Appendix B:")[1].split("## Appendix C:")[0]
    rows = [
        r.split(" | ")[0][2:] for r in defaults.splitlines() if re.match(r"^\| (?!Report deferral|Open question|-)", r)
    ]
    assert len(rows) == 25
    for number, label in enumerate(rows, start=6):
        (file,) = (ROOT / "docs/adr").glob(f"{number:04d}-*.md")
        record = file.read_text(encoding="utf-8")
        assert label in record
        for heading in ("Context", "Options", "Decision", "Consequences", "Reversal"):
            assert f"**{heading}**" in record


def test_owner_workflow_precedence_preserves_the_release_boundary():
    policy = (ROOT / "AGENTS.md").read_text(encoding="utf-8").split("## Where work comes from")[0]
    assert "stacked PRs" in policy and "three-PR cap" in policy
    assert "paper-only public beta" in policy and "M46.E13" in policy
    assert "owner" in policy and "live qualification" in policy
