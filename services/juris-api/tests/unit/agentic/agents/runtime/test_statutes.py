"""
check_statutes() (agentic/agents/runtime/statutes.py, JA-125): the statutes
a drafted document names, against the curated list in
data/indian_statutes.json.
"""

from __future__ import annotations

import pytest

from agentic.agents.runtime.statutes import (
    StatuteRegistry,
    check_statutes,
    default_registry,
    retry_reference,
)


def test_the_list_loads_and_every_entry_has_a_name_and_a_year() -> None:
    statutes = default_registry().statutes

    assert len(statutes) >= 14
    assert all(statute.name and 1800 < statute.year <= 2026 for statute in statutes)
    names = {statute.title for statute in statutes}
    assert "Transfer of Property Act, 1882" in names
    assert "Gujarat Stamp Act, 1958" in names
    # Unverified, so deliberately not listed.
    assert not any("1999" in name for name in names)


def test_section_ranges_are_recorded_only_where_confirmed() -> None:
    ranged = {s.name: (s.min_section, s.max_section) for s in default_registry().statutes}

    assert ranged["Transfer of Property Act"] == (1, 137)
    assert ranged["Bharatiya Nyaya Sanhita"] == (1, 358)
    assert ranged["Indian Contract Act"] == (None, None)


@pytest.mark.parametrize(
    "text",
    [
        "Section 106 of the Transfer of Property Act, 1882 governs notice.",
        "This deed shall be registered under the Registration Act, 1908.",
        "GOVERNING LAW The Indian Contract Act, 1872 applies.",
        "Stamp duty under the Gujarat Stamp Act, 1958 is borne by the Lessee.",
        "the Gujarat Rents, Hotel and Lodging House Rates Control Act, 1947",
        "as provided in Sections 105 and 106 of the Transfer of Property Act",
        "Section 106 of TPA",
        "subject to the Model Tenancy Act, 2021 where adopted",
        "under Section 138 of the Negotiable Instruments Act, 1881",
        "Section 302 of the Bharatiya Nyaya Sanhita, 2023",
        "Dated this 5th day of January, 2025 at Ahmedabad, Gujarat 380015.",
        "Clause 5 of this Agreement, 2024 edition",
        "Act No. 4 of 1882",
        "Section 5 of the Agreement",
    ],
)
def test_listed_statutes_and_non_statute_numbers_pass(text: str) -> None:
    assert check_statutes(text) is None


def test_an_invented_act_is_rejected_by_name() -> None:
    problem = check_statutes(
        "The Lessee is protected under the Rent Protection Act, 2011 and the Indian "
        "Contract Act, 1872."
    )

    assert problem is not None
    assert problem.reason == "unknown_statute"
    assert problem.statute == "Rent Protection Act, 2011"


def test_a_listed_act_with_the_wrong_year_is_rejected() -> None:
    problem = check_statutes("under the Gujarat Rent Control Act, 1999")

    assert problem is not None
    assert problem.reason == "year_mismatch"
    assert "1999" in problem.statute


def test_unlisted_words_before_a_listed_name_make_another_statute() -> None:
    problem = check_statutes("under the Gujarat Model Tenancy Act, 2021")

    assert problem is not None
    assert problem.reason == "unknown_statute"
    assert problem.statute == "Gujarat Model Tenancy Act, 2021"


def test_a_section_outside_the_recorded_range_is_rejected() -> None:
    problem = check_statutes("notice under Section 206 of the Transfer of Property Act, 1882")

    assert problem is not None
    assert problem.reason == "section_out_of_range"
    assert problem.statute == "Section 206 of the Transfer of Property Act, 1882"


def test_every_number_in_a_section_list_is_checked() -> None:
    problem = check_statutes("Sections 105, 106 and 400 of the TPA")

    assert problem is not None and "400" in problem.statute


def test_a_registry_can_come_from_other_data() -> None:
    registry = StatuteRegistry([])

    problem = check_statutes("the Indian Contract Act, 1872", registry)

    assert problem is not None and problem.reason == "unknown_statute"


def test_the_retry_names_the_listed_title_for_a_wrong_year() -> None:
    problem = check_statutes("Notice under the Transfer of Property Act, 1872.")

    assert problem is not None and problem.listed == ("Transfer of Property Act, 1882",)
    assert retry_reference(problem) == (
        'The previous draft named "Transfer of Property Act, 1872". '
        "That Act is on record as: Transfer of Property Act, 1882."
    )


def test_the_retry_gives_the_range_for_a_section_out_of_it() -> None:
    problem = check_statutes("Section 206 of the Transfer of Property Act, 1882 applies.")

    assert problem is not None and problem.reason == "section_out_of_range"
    assert "Transfer of Property Act, 1882 has sections 1-137 only." in retry_reference(problem)


def test_the_retry_names_no_title_for_an_unknown_act() -> None:
    problem = check_statutes("Registered under the Rent Protection Act, 2011.")

    assert problem is not None and problem.listed == ()
    assert retry_reference(problem).endswith("No Act by that name and year could be confirmed.")
