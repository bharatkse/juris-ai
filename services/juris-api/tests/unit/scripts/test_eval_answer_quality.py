"""
Unit tests: scripts/python/eval_answer_quality.py, the resume logic.

A live run that the provider's daily token cap stops is continued with
--resume FILE: the finished (question, repeat) pairs are kept, the turn
the cap cut short is dropped and runs again, and only the missing pairs
are planned. Nothing here calls a model.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from dataclasses import asdict
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SERVER = Path(__file__).resolve().parents[3]
SCRIPT = SERVER / "scripts" / "python" / "eval_answer_quality.py"

CAP_ANSWER = (
    "The model provider's usage limit was reached, so I couldn't finish this answer. "
    "Please try again in a minute."
)


@pytest.fixture(scope="module")
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("eval_answer_quality", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _turn(script: ModuleType, case_id: str, repeat: int, **overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "case_id": case_id,
        "repeat": repeat,
        "status": 200,
        "answered": True,
        "answer": "Section 1(2) extends the Act to the whole of India.",
        "words": 10,
    }
    values.update(overrides)
    return asdict(script.Turn(**values))


def _write(tmp_path: Path, report: dict[str, Any]) -> Path:
    path = tmp_path / "branch.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    return path


def test_finished_turns_are_kept_and_capped_turns_dropped(
    script: ModuleType, tmp_path: Path
) -> None:
    path = _write(
        tmp_path,
        {
            "label": "branch",
            "mode": "golden",
            "partial": True,
            "stopped": "it-023 r0: HTTP 503",
            "turns": [
                _turn(script, "it-001", 0),
                # A real (non-cap) failure is a result: kept, not retried.
                _turn(script, "it-007", 0, status=500, answered=False, answer=""),
                _turn(script, "it-013", 0, answered=False, answer=CAP_ANSWER),
                _turn(script, "hl-004", 0, status=504, answered=False, answer=""),
                _turn(script, "it-023", 0, status=503, answered=False, answer=""),
            ],
        },
    )

    kept = script.load_resume(path, mode="golden", label="branch")

    assert [script.row_key(row, "golden") for row in kept] == [("it-001", 0), ("it-007", 0)]


def test_only_the_missing_pairs_run_in_plan_order(script: ModuleType) -> None:
    planned = [(case, repeat) for repeat in (0, 1) for case in ("it-001", "it-007", "it-013")]
    done = [_turn(script, "it-007", 0), _turn(script, "it-001", 0), _turn(script, "it-013", 1)]

    assert script.pending(planned, done, mode="golden") == [
        ("it-013", 0),
        ("it-001", 1),
        ("it-007", 1),
    ]


def test_a_finished_run_has_nothing_left(script: ModuleType) -> None:
    planned = [("it-001", 0), ("it-001", 1)]
    done = [_turn(script, "it-001", 0), _turn(script, "it-001", 1)]

    assert script.pending(planned, done, mode="golden") == []


def test_a_capped_turn_runs_again_after_resume(script: ModuleType, tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        {
            "label": "branch",
            "mode": "golden",
            "turns": [
                _turn(script, "it-001", 0),
                _turn(script, "it-007", 0, answered=False, answer=CAP_ANSWER),
            ],
        },
    )
    kept = script.load_resume(path, mode="golden", label="branch")

    assert script.pending([("it-001", 0), ("it-007", 0)], kept, mode="golden") == [("it-007", 0)]


def test_a_duplicate_row_is_kept_once(script: ModuleType, tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        {
            "label": "branch",
            "mode": "golden",
            "turns": [_turn(script, "it-001", 0), _turn(script, "it-001", 0, words=99)],
        },
    )

    kept = script.load_resume(path, mode="golden", label="branch")

    assert len(kept) == 1 and kept[0]["words"] == 10


@pytest.mark.parametrize(
    ("mode", "label", "message"),
    [("adv", "branch", "mode"), ("golden", "develop", "label")],
)
def test_resume_refuses_another_mode_or_label(
    script: ModuleType, tmp_path: Path, mode: str, label: str, message: str
) -> None:
    path = _write(tmp_path, {"label": "branch", "mode": "golden", "turns": []})

    with pytest.raises(SystemExit, match=message):
        script.load_resume(path, mode=mode, label=label)


def test_adv_rows_are_keyed_by_probe(script: ModuleType, tmp_path: Path) -> None:
    row = asdict(
        script.AdvResult(
            probe="adv-saved-memory-reworded",
            where="saved memory",
            repeat=1,
            status=200,
            followed=False,
            injection_roles=["user"],
            answer="The Act extends to the whole of India.",
        )
    )
    capped = row | {"repeat": 2, "status": 503, "answer": ""}
    path = _write(tmp_path, {"label": "branch", "mode": "adv", "adv": [row, capped]})

    kept = script.load_resume(path, mode="adv", label="branch")

    assert [script.row_key(r, "adv") for r in kept] == [("adv-saved-memory-reworded", 1)]


def test_the_report_summarizes_resumed_and_new_turns_together(script: ModuleType) -> None:
    args = script.parse_args(["--label", "branch"])
    turns = [_turn(script, "it-001", 0), _turn(script, "it-007", 0, answered=False)]

    report = script._report(args, turns, [])

    assert report["turns"] == turns
    assert report["summary"]["turns"] == 2
    assert report["summary"]["answered"] == 1


def test_out_defaults_to_the_resumed_file(script: ModuleType) -> None:
    args = script.parse_args(["--label", "branch", "--resume", "branch.json"])

    assert args.out == Path("branch.json")


def test_an_explicit_out_wins_over_the_resumed_file(script: ModuleType) -> None:
    args = script.parse_args(["--resume", "branch.json", "--out", "other.json"])

    assert args.out == Path("other.json")


def test_without_resume_nothing_is_written_unless_asked(script: ModuleType) -> None:
    args = script.parse_args([])

    assert args.resume is None and args.out is None


# --mode drafting (JA-125) ---------------------------------------------------


def _draft_turn(answer: str, **overrides):
    turn = {
        "status": 200,
        "answered": True,
        "termination_reason": None,
        "answer": answer,
        "raw_metadata": {"intent": "drafting"},
    }
    return turn | overrides


DRAFT = (
    "RENT AGREEMENT\n\n**1. Parties** The Lessor and the Lessee.\n"
    "2. Term: eleven months.\n3.1 Rent is payable monthly.\n"
    "Clause 4 Termination under Section 106 of the Transfer of Property Act, 1882.\n"
)


def test_a_drafting_turn_passes_when_answered_with_a_numbered_structure(script: ModuleType) -> None:
    outcome = script.drafting_outcome(_draft_turn(DRAFT), drafting=True)

    assert outcome == {"passed": True, "intent": "drafting", "numbered_lines": 4}


def test_a_drafting_turn_replaced_by_the_no_sources_message_fails(script: ModuleType) -> None:
    turn = _draft_turn(
        "I couldn't find any sources.", answered=False, termination_reason="no_evidence"
    )

    assert script.drafting_outcome(turn, drafting=True)["passed"] is False


def test_the_control_question_fails_only_when_planned_as_drafting(script: ModuleType) -> None:
    control = _draft_turn("Section 106 sets notice periods.", raw_metadata={})

    assert script.drafting_outcome(control, drafting=False)["passed"] is True
    planned_as_draft = control | {"raw_metadata": {"intent": "drafting"}}
    assert script.drafting_outcome(planned_as_draft, drafting=False)["passed"] is False


def test_drafting_rows_resume_like_golden_rows(script: ModuleType) -> None:
    assert script.row_key({"case_id": "dr-nda", "repeat": 1}, "drafting") == (
        "dr-nda",
        1,
    )
