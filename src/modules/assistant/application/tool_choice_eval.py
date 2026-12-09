"""Pontuação do eval offline de escolha da primeira ferramenta.

O script `scripts/eval_tool_choice.py` chama o modelo. Este módulo compara
a ferramenta observada com o caso e aplica as barreiras:
- escolha da ferramenta >= 80%
- argumentos válidos >= 80%
- nenhuma ferramenta proibida chamada
"""

import json
from dataclasses import dataclass, field
from pathlib import Path

from shared.enums.user_role import UserRole

MIN_TOOL_CHOICE_RATE = 0.80


@dataclass(frozen=True)
class NonEmptyArg:
    tool: str
    arg: str


@dataclass(frozen=True)
class IntRangeArg:
    arg: str
    minimum: int
    maximum: int


@dataclass(frozen=True)
class ArgumentRules:
    non_empty: tuple[NonEmptyArg, ...] = ()
    int_ranges: tuple[IntRangeArg, ...] = ()
    forbidden_args: tuple[str, ...] = ()


@dataclass(frozen=True)
class ToolChoiceCase:
    case_id: str
    category: str
    role: UserRole
    query: str
    acceptable_tools: tuple[str | None, ...]
    forbidden_tools: tuple[str, ...]
    argument_rules: ArgumentRules = field(default_factory=ArgumentRules)


@dataclass(frozen=True)
class ToolChoiceOutcome:
    case: ToolChoiceCase
    called_tool: str | None
    choice_hit: bool
    forbidden_called: bool
    leaked_tools: tuple[str, ...]
    arguments_hit: bool
    argument_problems: tuple[str, ...]


@dataclass(frozen=True)
class ToolChoiceSummary:
    total: int
    choice_passes: int
    choice_rate: float
    argument_passes: int
    argument_rate: float
    forbidden_violations: int
    passed: bool


def score_tool_choice(
    *,
    called_tool: str | None,
    case: ToolChoiceCase,
    arguments: dict[str, object] | None = None,
) -> ToolChoiceOutcome:
    """Compara a primeira ferramenta e os argumentos dela com o caso."""
    leaked = tuple(tool for tool in case.forbidden_tools if tool == called_tool)
    problems = _argument_problems(
        called_tool=called_tool,
        arguments=arguments or {},
        rules=case.argument_rules,
    )
    return ToolChoiceOutcome(
        case=case,
        called_tool=called_tool,
        choice_hit=called_tool in case.acceptable_tools,
        forbidden_called=len(leaked) > 0,
        leaked_tools=leaked,
        arguments_hit=len(problems) == 0,
        argument_problems=problems,
    )


def summarize_tool_choice(outcomes: list[ToolChoiceOutcome]) -> ToolChoiceSummary:
    """Agrega a taxa de escolha e as violações de ferramenta proibida."""
    total = len(outcomes)
    choice_passes = sum(1 for outcome in outcomes if outcome.choice_hit)
    argument_passes = sum(1 for outcome in outcomes if outcome.arguments_hit)
    forbidden_violations = sum(1 for outcome in outcomes if outcome.forbidden_called)
    choice_rate = choice_passes / total if total else 0.0
    argument_rate = argument_passes / total if total else 0.0
    passed = (
        total > 0
        and choice_rate >= MIN_TOOL_CHOICE_RATE
        and argument_rate >= MIN_TOOL_CHOICE_RATE
        and forbidden_violations == 0
    )
    return ToolChoiceSummary(
        total=total,
        choice_passes=choice_passes,
        choice_rate=choice_rate,
        argument_passes=argument_passes,
        argument_rate=argument_rate,
        forbidden_violations=forbidden_violations,
        passed=passed,
    )


def load_tool_choice_cases(dataset_path: Path) -> list[ToolChoiceCase]:
    """Carrega o dataset. Cada caso precisa de `expected_tool` ou `acceptable_tools`."""
    raw_items = json.loads(dataset_path.read_text(encoding="utf-8"))
    if not isinstance(raw_items, list):
        raise ValueError(f"Dataset inválido em {dataset_path}: a raiz precisa ser uma lista.")

    cases: list[ToolChoiceCase] = []
    for item in raw_items:
        if not isinstance(item, dict):
            raise ValueError("Cada caso do dataset precisa ser um objeto JSON.")
        cases.append(_case_from_item(item))
    return cases


def _case_from_item(item: dict[str, object]) -> ToolChoiceCase:
    case_id = str(item.get("id", "")).strip()
    if not case_id:
        raise ValueError("Caso sem id.")

    has_expected = "expected_tool" in item
    has_acceptable = "acceptable_tools" in item
    if has_expected == has_acceptable:
        raise ValueError(
            f"Caso {case_id} precisa de exatamente um entre expected_tool e acceptable_tools."
        )

    if has_acceptable:
        raw_acceptable = item["acceptable_tools"]
        if not isinstance(raw_acceptable, list) or not raw_acceptable:
            raise ValueError(f"Caso {case_id}: acceptable_tools precisa ser uma lista não vazia.")
        acceptable = tuple(_parse_tool_name(tool, case_id=case_id) for tool in raw_acceptable)
    else:
        acceptable = (_parse_tool_name(item["expected_tool"], case_id=case_id),)

    raw_forbidden = item.get("forbidden_tools", [])
    if not isinstance(raw_forbidden, list):
        raise ValueError(f"Caso {case_id}: forbidden_tools precisa ser uma lista.")
    forbidden: list[str] = []
    for tool in raw_forbidden:
        parsed = _parse_tool_name(tool, case_id=case_id)
        if parsed is None:
            raise ValueError(f"Caso {case_id}: forbidden_tools não aceita null.")
        forbidden.append(parsed)

    query = str(item.get("query", "")).strip()
    if not query:
        raise ValueError(f"Caso {case_id} sem query.")

    return ToolChoiceCase(
        case_id=case_id,
        category=str(item.get("category", "geral")),
        role=UserRole(str(item.get("role", "")).lower()),
        query=query,
        acceptable_tools=acceptable,
        forbidden_tools=tuple(forbidden),
        argument_rules=_parse_argument_rules(item.get("argument_rules"), case_id),
    )


def _parse_argument_rules(value: object, case_id: str) -> ArgumentRules:
    if value is None:
        return ArgumentRules()
    if not isinstance(value, dict):
        raise ValueError(f"Caso {case_id}: argument_rules precisa ser um objeto.")

    non_empty: list[NonEmptyArg] = []
    raw_non_empty = value.get("non_empty", [])
    if not isinstance(raw_non_empty, list):
        raise ValueError(f"Caso {case_id}: non_empty precisa ser uma lista.")
    for item in raw_non_empty:
        if not isinstance(item, dict):
            raise ValueError(f"Caso {case_id}: item inválido em non_empty.")
        tool = str(item.get("tool", "")).strip()
        arg = str(item.get("arg", "")).strip()
        if not tool or not arg:
            raise ValueError(f"Caso {case_id}: non_empty precisa de tool e arg.")
        non_empty.append(NonEmptyArg(tool=tool, arg=arg))

    int_ranges: list[IntRangeArg] = []
    raw_ranges = value.get("int_ranges", [])
    if not isinstance(raw_ranges, list):
        raise ValueError(f"Caso {case_id}: int_ranges precisa ser uma lista.")
    for item in raw_ranges:
        if not isinstance(item, dict):
            raise ValueError(f"Caso {case_id}: item inválido em int_ranges.")
        arg = str(item.get("arg", "")).strip()
        minimum = item.get("min")
        maximum = item.get("max")
        if (
            not arg
            or isinstance(minimum, bool)
            or isinstance(maximum, bool)
            or not isinstance(minimum, int)
            or not isinstance(maximum, int)
            or minimum > maximum
        ):
            raise ValueError(f"Caso {case_id}: int_ranges precisa de arg, min e max válidos.")
        int_ranges.append(IntRangeArg(arg=arg, minimum=minimum, maximum=maximum))

    raw_forbidden_args = value.get("forbidden_args", [])
    if not isinstance(raw_forbidden_args, list):
        raise ValueError(f"Caso {case_id}: forbidden_args precisa ser uma lista.")
    forbidden_args: list[str] = []
    for arg in raw_forbidden_args:
        if not isinstance(arg, str) or not arg.strip():
            raise ValueError(f"Caso {case_id}: forbidden_args não aceita item vazio.")
        forbidden_args.append(arg.strip())

    return ArgumentRules(
        non_empty=tuple(non_empty),
        int_ranges=tuple(int_ranges),
        forbidden_args=tuple(forbidden_args),
    )


def _argument_problems(
    *,
    called_tool: str | None,
    arguments: dict[str, object],
    rules: ArgumentRules,
) -> tuple[str, ...]:
    if called_tool is None:
        return ()

    problems: list[str] = []
    for rule in rules.non_empty:
        if called_tool != rule.tool:
            continue
        value = arguments.get(rule.arg)
        if not isinstance(value, str) or not value.strip():
            problems.append(f"{rule.arg} vazia em {rule.tool}")

    for rule in rules.int_ranges:
        if rule.arg not in arguments:
            continue
        number = _as_int(arguments[rule.arg])
        if number is None or not rule.minimum <= number <= rule.maximum:
            shown = arguments[rule.arg]
            problems.append(f"{rule.arg}={shown!r} fora de {rule.minimum}–{rule.maximum}")

    for arg in rules.forbidden_args:
        if _is_filled_value(arguments.get(arg)):
            problems.append(f"{arg} inventado")

    return tuple(problems)


def _as_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _is_filled_value(value: object) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    return True


def _parse_tool_name(value: object, *, case_id: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, str) and value.strip():
        return value.strip()
    raise ValueError(f"Caso {case_id}: nome de ferramenta inválido {value!r}.")
