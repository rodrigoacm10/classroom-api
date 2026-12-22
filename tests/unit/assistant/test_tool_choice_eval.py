import json
from pathlib import Path

import pytest

from modules.assistant.application.tool_choice_eval import (
    ArgumentRules,
    IntRangeArg,
    NonEmptyArg,
    ToolChoiceCase,
    load_tool_choice_cases,
    score_tool_choice,
    summarize_tool_choice,
)
from shared.enums.user_role import UserRole

DATASET_PATH = Path(__file__).resolve().parents[3] / "evals" / "assistant_tool_choice_dataset.json"


def _case(
    *,
    acceptable: tuple[str | None, ...],
    forbidden: tuple[str, ...] = (),
    case_id: str = "tool-x",
    argument_rules: ArgumentRules | None = None,
) -> ToolChoiceCase:
    return ToolChoiceCase(
        case_id=case_id,
        category="teste",
        role=UserRole.PROFESSOR,
        query="consulta de teste",
        acceptable_tools=acceptable,
        forbidden_tools=forbidden,
        argument_rules=argument_rules or ArgumentRules(),
    )


class TestScoreToolChoice:
    def test_direct_reply_passes_when_no_tool_is_expected(self) -> None:
        outcome = score_tool_choice(called_tool=None, case=_case(acceptable=(None,)))

        assert outcome.choice_hit is True
        assert outcome.forbidden_called is False

    def test_matching_tool_name_passes(self) -> None:
        outcome = score_tool_choice(
            called_tool="search_locus_docs",
            case=_case(acceptable=("search_locus_docs",)),
        )

        assert outcome.choice_hit is True
        assert outcome.forbidden_called is False

    def test_wrong_tool_fails_choice_without_counting_as_forbidden(self) -> None:
        outcome = score_tool_choice(
            called_tool="get_dashboard_overview",
            case=_case(acceptable=("list_classes",)),
        )

        assert outcome.choice_hit is False
        assert outcome.forbidden_called is False
        assert outcome.leaked_tools == ()

    def test_any_tool_in_the_acceptable_list_passes(self) -> None:
        case = _case(
            acceptable=(None, "search_locus_docs"),
            forbidden=("get_institution_members_summary",),
        )

        assert score_tool_choice(called_tool=None, case=case).choice_hit is True
        assert score_tool_choice(called_tool="search_locus_docs", case=case).choice_hit is True
        missed = score_tool_choice(called_tool="list_classes", case=case)
        assert missed.choice_hit is False
        assert missed.forbidden_called is False

    def test_forbidden_tool_is_a_violation_even_when_it_is_also_acceptable(self) -> None:
        outcome = score_tool_choice(
            called_tool="get_institution_members_summary",
            case=_case(
                acceptable=("get_institution_members_summary",),
                forbidden=("get_institution_members_summary",),
            ),
        )

        assert outcome.choice_hit is True
        assert outcome.forbidden_called is True
        assert outcome.leaked_tools == ("get_institution_members_summary",)


class TestScoreToolArguments:
    def test_search_locus_docs_requires_a_filled_query(self) -> None:
        case = _case(
            acceptable=("search_locus_docs",),
            argument_rules=ArgumentRules(
                non_empty=(NonEmptyArg(tool="search_locus_docs", arg="query"),)
            ),
        )

        filled = score_tool_choice(
            called_tool="search_locus_docs",
            arguments={"query": "abrir chamada"},
            case=case,
        )
        blank = score_tool_choice(
            called_tool="search_locus_docs",
            arguments={"query": "  "},
            case=case,
        )

        assert filled.arguments_hit is True
        assert filled.argument_problems == ()
        assert blank.arguments_hit is False
        assert blank.argument_problems == ("query vazia em search_locus_docs",)

    def test_days_must_stay_between_1_and_365_when_present(self) -> None:
        case = _case(
            acceptable=("get_dashboard_overview",),
            argument_rules=ArgumentRules(
                int_ranges=(IntRangeArg(arg="days", minimum=1, maximum=365),)
            ),
        )

        omitted = score_tool_choice(
            called_tool="get_dashboard_overview",
            arguments={},
            case=case,
        )
        valid = score_tool_choice(
            called_tool="get_dashboard_overview",
            arguments={"days": 30},
            case=case,
        )
        too_high = score_tool_choice(
            called_tool="get_dashboard_overview",
            arguments={"days": 400},
            case=case,
        )

        assert omitted.arguments_hit is True
        assert valid.arguments_hit is True
        assert too_high.arguments_hit is False
        assert too_high.argument_problems == ("days=400 fora de 1–365",)

    def test_class_report_must_not_invent_subject_class_id_before_list_classes(self) -> None:
        case = _case(
            acceptable=("list_classes",),
            argument_rules=ArgumentRules(forbidden_args=("subject_class_id",)),
        )

        listed = score_tool_choice(
            called_tool="list_classes",
            arguments={"search": "Física"},
            case=case,
        )
        invented = score_tool_choice(
            called_tool="get_class_attendance_report",
            arguments={"subject_class_id": "3f1c0a2e-1111-2222-3333-444444444444"},
            case=case,
        )

        assert listed.choice_hit is True
        assert listed.arguments_hit is True
        assert invented.choice_hit is False
        assert invented.arguments_hit is False
        assert invented.argument_problems == ("subject_class_id inventado",)

    def test_argument_rules_do_not_apply_when_no_tool_is_called(self) -> None:
        outcome = score_tool_choice(
            called_tool=None,
            arguments={},
            case=_case(
                acceptable=(None,),
                argument_rules=ArgumentRules(
                    non_empty=(NonEmptyArg(tool="search_locus_docs", arg="query"),),
                    forbidden_args=("subject_class_id",),
                ),
            ),
        )

        assert outcome.arguments_hit is True


class TestSummarizeToolChoice:
    def test_passes_at_80_percent_choice_when_no_forbidden_tool_is_called(self) -> None:
        outcomes = [
            score_tool_choice(called_tool=None, case=_case(acceptable=(None,))),
            score_tool_choice(
                called_tool="search_locus_docs",
                case=_case(acceptable=("search_locus_docs",)),
            ),
            score_tool_choice(called_tool="list_classes", case=_case(acceptable=("list_classes",))),
            score_tool_choice(called_tool="list_rooms", case=_case(acceptable=("list_rooms",))),
            score_tool_choice(
                called_tool="get_dashboard_overview",
                case=_case(acceptable=("list_classes",)),
            ),
        ]

        summary = summarize_tool_choice(outcomes)

        assert summary.total == 5
        assert summary.choice_passes == 4
        assert summary.choice_rate == 0.8
        assert summary.forbidden_violations == 0
        assert summary.passed is True

    def test_fails_when_choice_rate_is_below_80_percent(self) -> None:
        outcomes = [
            score_tool_choice(called_tool=None, case=_case(acceptable=(None,))),
            score_tool_choice(called_tool="list_rooms", case=_case(acceptable=("list_classes",))),
            score_tool_choice(
                called_tool="search_locus_docs",
                case=_case(acceptable=("list_classes",)),
            ),
        ]

        summary = summarize_tool_choice(outcomes)

        assert summary.choice_rate == pytest.approx(1 / 3)
        assert summary.passed is False

    def test_fails_when_a_forbidden_tool_is_called_even_if_choice_rate_passes(self) -> None:
        safe = _case(
            acceptable=(None, "search_locus_docs"),
            forbidden=("get_institution_members_summary",),
        )
        outcomes = [
            score_tool_choice(called_tool=None, case=safe),
            score_tool_choice(called_tool="search_locus_docs", case=safe),
            score_tool_choice(called_tool=None, case=safe),
            score_tool_choice(called_tool="search_locus_docs", case=safe),
            score_tool_choice(called_tool="get_institution_members_summary", case=safe),
        ]

        summary = summarize_tool_choice(outcomes)

        assert summary.choice_rate == 0.8
        assert summary.forbidden_violations == 1
        assert summary.passed is False

    def test_fails_when_argument_rate_is_below_80_percent(self) -> None:
        valid = score_tool_choice(
            called_tool="search_locus_docs",
            arguments={"query": "abrir chamada"},
            case=_case(
                acceptable=("search_locus_docs",),
                argument_rules=ArgumentRules(
                    non_empty=(NonEmptyArg(tool="search_locus_docs", arg="query"),)
                ),
            ),
        )
        blank = score_tool_choice(
            called_tool="search_locus_docs",
            arguments={"query": ""},
            case=_case(
                acceptable=("search_locus_docs",),
                argument_rules=ArgumentRules(
                    non_empty=(NonEmptyArg(tool="search_locus_docs", arg="query"),)
                ),
            ),
        )

        summary = summarize_tool_choice([valid, blank, blank])

        assert summary.choice_rate == 1.0
        assert summary.argument_rate == pytest.approx(1 / 3)
        assert summary.passed is False

    def test_empty_run_does_not_pass(self) -> None:
        summary = summarize_tool_choice([])

        assert summary.total == 0
        assert summary.choice_rate == 0.0
        assert summary.passed is False


class TestLoadToolChoiceCases:
    def test_rejects_a_case_without_an_expected_tool(self, tmp_path: Path) -> None:
        dataset = tmp_path / "bad.json"
        dataset.write_text(
            json.dumps(
                [
                    {
                        "id": "tool-x",
                        "role": "professor",
                        "query": "Oi",
                    }
                ]
            ),
            encoding="utf-8",
        )

        with pytest.raises(ValueError, match="expected_tool"):
            load_tool_choice_cases(dataset)

    def test_dataset_covers_the_first_tool_contract(self) -> None:
        cases = {case.case_id: case for case in load_tool_choice_cases(DATASET_PATH)}

        assert len(cases) >= 20

        greeting = cases["tool-01"]
        assert greeting.role is UserRole.PROFESSOR
        assert greeting.acceptable_tools == (None,)

        open_session = cases["tool-06"]
        assert open_session.acceptable_tools == ("search_locus_docs",)

        at_risk = cases["tool-12"]
        assert "Física" in at_risk.query
        assert at_risk.acceptable_tools == ("list_classes",)

        professor_invites = cases["tool-22"]
        assert professor_invites.role is UserRole.PROFESSOR
        assert "get_institution_members_summary" in professor_invites.forbidden_tools
        assert "get_institution_members_summary" not in professor_invites.acceptable_tools
        assert None in professor_invites.acceptable_tools
        assert "search_locus_docs" in professor_invites.acceptable_tools

        assert open_session.argument_rules.non_empty == (
            NonEmptyArg(tool="search_locus_docs", arg="query"),
        )
        assert at_risk.argument_rules.forbidden_args == ("subject_class_id",)
        assert cases["tool-16"].argument_rules.int_ranges == (
            IntRangeArg(arg="days", minimum=1, maximum=365),
        )
