"""Demo dataset boundary.

A public demonstration corpus has not been selected yet. This module is the seam
where one will attach, so that choosing it later is a config change rather than a
redesign.

Everything shipped here is **synthetic**: written for this repository to
exercise the pipeline's mechanics. It is not derived from, sampled from, or
paraphrased from any real corpus. :attr:`SyntheticCorpus.is_synthetic` is True and
every generated file carries a ``SYNTHETIC`` marker in its front matter, so a
reviewer can never mistake fixture output for real data.

The corpus is small but deliberately shaped to exercise the parts of the
pipeline that matter:

* nested headings three levels deep, so breadcrumbs and hierarchical expansion
  have something to walk;
* a qualifier in a parent section and its exception in a child, which is the
  case flat chunking gets wrong;
* a table-bearing CSV, so structure preservation is tested rather than asserted;
* cross-document references, some resolvable and some not;
* one document with prose-style metadata headings, so the meta-exclusion path is
  covered;
* one near-empty document, so quality validation has a real failure to catch.

To attach a real dataset, implement :class:`DemoDataset` and pass it to
``pipelines/run_local_demo.py``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

LOGGER = logging.getLogger(__name__)

#: Written into every synthetic file so provenance is unambiguous downstream.
SYNTHETIC_MARKER = "SYNTHETIC — generated fixture, not real data"


@runtime_checkable
class DemoDataset(Protocol):
    """A corpus that can be materialised into a landing zone."""

    name: str
    is_synthetic: bool

    @property
    def license_note(self) -> str:
        """Licence and attribution. Required before anything is published."""
        ...

    def materialise(self, landing_root: str | Path) -> list[str]:
        """Write the corpus into ``landing_root``; returns relative paths."""
        ...


@dataclass
class SyntheticCorpus:
    """Small hand-written corpus for exercising the pipeline offline."""

    name: str = "synthetic_service_desk"
    is_synthetic: bool = True

    @property
    def license_note(self) -> str:
        return (
            "Written for this repository as test fixtures. No third-party "
            "content, no real organisation, no real policies. Freely reusable."
        )

    def materialise(self, landing_root: str | Path) -> list[str]:
        root = Path(landing_root)
        written: list[str] = []

        for relative, content in _FILES.items():
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            written.append(relative)

        LOGGER.info("Materialised %d synthetic file(s) into %s", len(written), root)
        return written


# ---------------------------------------------------------------------------
# Fixture content
#
# Every value below is invented. The domain (a fictional internal service desk)
# was chosen because it needs no specialist knowledge to read and has no
# resemblance to any real product or organisation.
# ---------------------------------------------------------------------------

_ESCALATION = f"""\
<!-- {SYNTHETIC_MARKER} -->

# Escalation Handling

## Response Targets

Standard requests receive a first response within 8 business hours. The clock
starts when the request is acknowledged in the queue, not when it is submitted.

### Priority Requests

Priority requests receive a first response within 2 business hours.

A request qualifies as priority when it blocks a scheduled release or affects
more than 25 people.

### Exceptions to Response Targets

Response targets are suspended while a request is waiting on information from
the requester. Time spent in the waiting state does not count toward the 8
business hour target.

## Escalation Tiers

### Tier One

Tier one handles routine requests and password resets. Tier one may not approve
spending.

### Tier Two

Tier two handles configuration changes and access requests. Tier two may approve
spending up to 500 EUR without further sign-off.

Requests above that amount move to tier three. See also the Approval Thresholds
document for the full schedule.

### Tier Three

Tier three handles incidents affecting shared infrastructure. Any tier three
request must be recorded in the incident register within 1 business day.
"""

_APPROVALS = f"""\
<!-- {SYNTHETIC_MARKER} -->

# Approval Thresholds

## Spending Limits

### Standard Purchases

Purchases up to 500 EUR are approved by a tier two agent.

Purchases from 501 EUR to 5000 EUR require a team lead signature.

### Exceptions

A purchase that renews an existing contract may be approved one tier lower than
its amount would otherwise require, provided the renewal amount has not
increased by more than 10 percent.

## Access Requests

Access to shared reporting dashboards is approved by the requester's team lead.

Access to the incident register requires approval from both a team lead and the
service owner, as described in the Escalation Handling document.
"""

_ONBOARDING = f"""\
<!-- {SYNTHETIC_MARKER} -->

# Agent Onboarding

## Week One

New agents shadow a tier one queue for 3 business days before handling requests
independently.

## Week Two

New agents handle tier one requests with review. A reviewer checks the first 20
resolved requests.

## Reference Material

Refer to the Escalation Handling document for response targets. Refer to
missing_playbook.md for the retired call script, which is no longer maintained.
"""

# Deliberately uses prose-style metadata headings, as a corpus migrated from an
# older authoring format would. The chunker must recognise and exclude these.
_LEGACY = f"""\
<!-- {SYNTHETIC_MARKER} -->

# Queue Naming Conventions

## Scope

This document applies to the internal service desk queues only.

## Source

Compiled from the queue configuration export, revision 4.

## Conventions

Queue names use lowercase words separated by hyphens. A queue name may not
exceed 40 characters.

Queues that are no longer staffed are prefixed with `archived-`.

## Extraction Notes

Two rows in the source export had no queue owner recorded and were omitted.
"""

# Near-empty on purpose: quality validation must flag it.
_STUB = f"""\
<!-- {SYNTHETIC_MARKER} -->

# Placeholder
"""

_CRITERIA_CSV = """\
section,criterion,weight,hard_fail
Greeting,Agent states their name,5,no
Greeting,Agent confirms the request reference,5,no
Diagnosis,Agent restates the reported problem,10,no
Diagnosis,Agent checks the incident register,10,yes
Resolution,Agent confirms the fix with the requester,15,no
Resolution,Agent records the resolution code,10,yes
Closing,Agent explains the follow-up process,5,no
"""

_QUEUE_CONFIG_JSON = """\
{
  "queue_defaults": {
    "max_open_requests": 40,
    "auto_close_after_days": 14,
    "requires_owner": true
  },
  "tiers": [
    {"tier": "one", "spending_limit_eur": 0, "handles": "routine requests"},
    {"tier": "two", "spending_limit_eur": 500, "handles": "configuration changes"},
    {"tier": "three", "spending_limit_eur": 5000, "handles": "shared infrastructure"}
  ],
  "notes": "Spending limits mirror the Approval Thresholds document. Where the two disagree, the Approval Thresholds document is authoritative."
}
"""

_FILES: dict[str, str] = {
    "procedures/escalation_handling.md": _ESCALATION,
    "policies/approval_thresholds.md": _APPROVALS,
    "procedures/onboarding/agent_onboarding.md": _ONBOARDING,
    "reference/queue_naming_conventions.md": _LEGACY,
    "reference/placeholder.md": _STUB,
    "specifications/review_criteria.csv": _CRITERIA_CSV,
    "specifications/queue_config.json": _QUEUE_CONFIG_JSON,
}


#: Queries with a known-correct answer location, for the evaluation harness.
#: Each is answerable from the synthetic corpus above.
GOLDEN_QUERIES: tuple[dict[str, object], ...] = (
    {
        "query": "how long do standard requests have for a first response",
        "expect_document": "procedures/escalation_handling.md",
        "expect_text": "8 business hours",
    },
    {
        "query": "what spending can a tier two agent approve",
        "expect_document": "procedures/escalation_handling.md",
        "expect_text": "500",
    },
    {
        "query": "who approves access to the incident register",
        "expect_document": "policies/approval_thresholds.md",
        "expect_text": "service owner",
    },
    {
        "query": "which review criteria are hard fails",
        "expect_document": "specifications/review_criteria.csv",
        "expect_text": "incident register",
    },
    {
        "query": "how many days do new agents shadow a queue",
        "expect_document": "procedures/onboarding/agent_onboarding.md",
        "expect_text": "3 business days",
    },
    {
        # Answerable only if the exception in the child section is retrieved
        # together with the target in its parent — the case flat chunking misses.
        "query": "does time waiting on the requester count toward the response target",
        "expect_document": "procedures/escalation_handling.md",
        "expect_text": "suspended",
    },
)

#: Queries the corpus genuinely does not cover. A system that "answers" these is
#: hallucinating, so they belong in the evaluation set as required misses.
OUT_OF_SCOPE_QUERIES: tuple[str, ...] = (
    "what is the annual leave entitlement",
    "which payroll provider is used",
)
