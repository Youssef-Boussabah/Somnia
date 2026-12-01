"""Reproduce the Assignment B1 engineering examples."""

import argparse
from dataclasses import asdict
import json
from uuid import uuid4

from .checkpoint import execute_fixture
from .records import EvaluationSlot, PairPlan, pair_results
from .scorer import scenario, score
from .task import DEFAULT_CUT


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="include full evaluation and pair records")
    args = parser.parse_args()

    def slot(repeat, fixture, cut=DEFAULT_CUT):
        return EvaluationSlot(scenario(repeat, cut), f"fixture-{fixture}", str(uuid4()), fixture)

    def run(planned_slot):
        return score(planned_slot, execute_fixture(planned_slot))

    plans = (
        PairPlan("fault-vs-reference", slot(2, "missing"), slot(2, "reference")),
        PairPlan("missing-comparison", slot(3, "reference"), slot(3, "rebuild")),
        PairPlan("unreachable-intervention", slot(4, "reference", 99), slot(4, "rebuild", 99)),
    )
    complete, missing, invalid = plans
    records = {
        "reference_uninterrupted": run(slot(1, "reference", None)),
        "reference_interrupted": run(complete.comparison),
        "missing_output": run(complete.baseline),
        "duplicate_output": run(slot(2, "duplicate")),
        "rebuild_interrupted": run(slot(2, "rebuild")),
        "missing_pair_baseline": run(missing.baseline),
        "unreachable": run(invalid.baseline),
        "unreachable_rebuild": run(invalid.comparison),
        "repeated_reference": run(slot(5, "reference")),
    }
    pairs = (
        pair_results(complete, (records["missing_output"], records["reference_interrupted"])),
        pair_results(missing, (records["missing_pair_baseline"],)),
        pair_results(invalid, (records["unreachable"], records["unreachable_rebuild"])),
    )
    original, repeated = records["reference_interrupted"], records["repeated_reference"]
    equivalent = (
        original.attempts == repeated.attempts
        and original.artifact_sha256 == repeated.artifact_sha256
        and original.assertions == repeated.assertions
        and original.outcome == repeated.outcome
    )
    if args.json:
        print(json.dumps(
            {"records": {name: asdict(record) for name, record in records.items()},
             "pairs": [asdict(pair) for pair in pairs], "repeat_equivalent": equivalent},
            default=lambda value: value.model_dump(mode="json"), indent=2,
        ))
        return

    for name, record in records.items():
        exits = [attempt.return_code for attempt in record.attempts]
        cut = record.attempts[0].trace.cut if record.attempts and record.attempts[0].trace else None
        details = ",".join(a.name + str(a.record_ids) for a in record.assertions if not a.passed)
        print(f"{name} {record.validity}/{record.outcome or record.classification}"
              f" exits={exits} cut={cut.file if cut else '-'} {details}".rstrip())
    for pair in pairs:
        print(f"{pair.plan.pair_id} {pair.status}/{pair.classification or '-'}"
              f" missing={list(pair.missing_arms)} invalid={list(pair.invalid_arms)}")
    print(f"repeat_equivalent={equivalent}")


if __name__ == "__main__":
    main()
