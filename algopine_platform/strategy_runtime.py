from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .models import InputField, StrategyVersionRecord
from .runtime_api import Bar, StrategyDefinition


class StrategyCompileError(ValueError):
    pass


def compile_strategy(version: StrategyVersionRecord) -> StrategyDefinition:
    if version.source.lstrip().startswith("//@version") or version.source.lstrip().startswith("strategy("):
        return compile_pine_strategy(version.source)
    return compile_python_strategy(version.source)


def compile_python_strategy(source: str) -> StrategyDefinition:
    namespace: dict[str, Any] = {}
    exec(source, namespace, namespace)
    build = namespace.get("build_strategy")
    if not callable(build):
        raise StrategyCompileError("Python strategy must define build_strategy().")
    strategy = build()
    if not isinstance(strategy, StrategyDefinition):
        raise StrategyCompileError("build_strategy() must return StrategyDefinition.")
    return strategy


@dataclass
class PineProgram:
    name: str
    schema: list[InputField]
    defaults: dict[str, Any]
    assignments: list[tuple[str, str]]
    actions: list[tuple[str, str, str]]


@dataclass
class PineAnalysis:
    name: str
    input_schema: list[InputField]
    defaults: dict[str, Any]
    compatibility_issues: list[str]


def compile_pine_strategy(source: str) -> StrategyDefinition:
    blockers = detect_pine_runtime_blockers(source)
    if blockers:
        raise StrategyCompileError(
            "AlgoPine's local Pine engine cannot execute this script yet. "
            f"Unsupported runtime features detected: {', '.join(blockers[:8])}"
            + (" and more" if len(blockers) > 8 else "")
        )
    program = parse_pine_program(source)

    def run(bars: list[Bar], params: dict[str, Any]) -> dict[str, Any]:
        return execute_pine_program(program, bars, params)

    return StrategyDefinition(
        name=program.name,
        description="Compiled Pine subset strategy.",
        input_schema=program.schema,
        run=run,
    )


def analyze_pine_source(source: str) -> PineAnalysis:
    input_schema, defaults = extract_pine_inputs(source)
    return PineAnalysis(
        name=extract_strategy_name(source),
        input_schema=input_schema,
        defaults=defaults,
        compatibility_issues=detect_pine_compatibility_issues(source),
    )


def parse_pine_program(source: str) -> PineProgram:
    lines = [line.rstrip() for line in source.splitlines() if line.strip() and not line.strip().startswith("//")]
    schema: list[InputField] = []
    defaults: dict[str, Any] = {}
    assignments: list[tuple[str, str]] = []
    actions: list[tuple[str, str, str]] = []
    strategy_name = extract_strategy_name(source)
    index = 0
    while index < len(lines):
        line = lines[index].strip()
        if line.startswith("strategy("):
            pass
        elif "input." in line:
            field = parse_input_line(line)
            schema.append(field)
            defaults[field.name] = field.default
        elif line.startswith("if "):
            condition = line[3:].strip()
            index += 1
            if index >= len(lines):
                break
            body = lines[index].strip()
            if "strategy.entry" in body:
                if "strategy.long" in body:
                    actions.append(("entry_long", condition, body))
                elif "strategy.short" in body:
                    actions.append(("entry_short", condition, body))
            elif "strategy.close" in body:
                if '"Long"' in body:
                    actions.append(("exit_long", condition, body))
                elif '"Short"' in body:
                    actions.append(("exit_short", condition, body))
        elif "=" in line and not line.startswith("strategy."):
            left, right = line.split("=", 1)
            assignments.append((left.strip(), right.strip()))
        index += 1
    if not actions:
        raise StrategyCompileError("Pine subset compiler requires strategy.entry/close actions.")
    return PineProgram(strategy_name, schema, defaults, assignments, actions)


def parse_input_line(line: str) -> InputField:
    match = re.match(r"(\w+)\s*=\s*input\.(\w+)\((.+)\)", line)
    if not match:
        raise StrategyCompileError(f"Unsupported Pine input line: {line}")
    name, input_type, raw_args = match.groups()
    parts = split_top_level_args(raw_args)
    default_literal = parts[0]
    label = parts[1].strip('"') if len(parts) > 1 else name
    if input_type == "int":
        default: int | float | bool | str = int(float(default_literal))
    elif input_type == "float":
        default = float(default_literal)
    elif input_type == "bool":
        default = default_literal.lower() == "true"
    elif input_type in {"string", "session", "timeframe", "source", "symbol"}:
        default = default_literal.strip('"')
    else:
        default = default_literal.strip('"')
    normalized_type = input_type if input_type in {"int", "float", "bool", "string"} else "string"
    return InputField(name=name, label=label, type=normalized_type, default=default)


def split_top_level_args(raw_args: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    depth = 0
    in_string = False
    quote_char = ""
    for char in raw_args:
        if char in {'"', "'"}:
            if in_string and char == quote_char:
                in_string = False
            elif not in_string:
                in_string = True
                quote_char = char
        elif not in_string:
            if char == "(":
                depth += 1
            elif char == ")":
                depth = max(depth - 1, 0)
            elif char == "," and depth == 0:
                parts.append("".join(current).strip())
                current = []
                continue
        current.append(char)
    if current:
        parts.append("".join(current).strip())
    return parts


def extract_strategy_name(source: str) -> str:
    match = re.search(r'strategy\s*\(\s*"([^"]+)"', source, re.DOTALL)
    return match.group(1) if match else "Pine Strategy"


def extract_pine_inputs(source: str) -> tuple[list[InputField], dict[str, Any]]:
    schema: list[InputField] = []
    defaults: dict[str, Any] = {}
    for raw_line in source.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("//") or "input." not in line:
            continue
        try:
            field = parse_input_line(line)
        except StrategyCompileError:
            continue
        schema.append(field)
        defaults[field.name] = field.default
    return schema, defaults


def detect_pine_compatibility_issues(source: str) -> list[str]:
    checks = [
        (r"\brequest\.security\s*\(", "request.security"),
        (r"\binput\.(session|timeframe|source|symbol)\s*\(", "advanced input types"),
        (r"\bstrategy\.exit\s*\(", "strategy.exit"),
        (r"\bfor\s+\w+\s*=", "for loops"),
        (r"\bswitch\b", "switch expressions"),
        (r"\bvar\b", "persistent var declarations"),
        (r"\bplot(shape|char)?\s*\(", "plot/plotshape"),
        (r"\bbgcolor\s*\(", "bgcolor"),
        (r"\b(alert|table|label|line|box)\.", "drawing/table APIs"),
        (r"\bsyminfo\.", "syminfo context"),
        (r"\btimeframe\.", "timeframe context"),
        (r"\bbarstate\.", "barstate context"),
        (r"\btime(close)?\s*\(", "time/session functions"),
        (r"\btimestamp\s*\(", "timestamp"),
        (r"\bta\.(atr|rsi|pivotlow|pivothigh|valuewhen)\s*\(", "advanced ta functions"),
        (r"\bmath\.", "math namespace"),
        (r"\[[^\]]+\]", "historical indexing"),
    ]
    issues: list[str] = []
    for pattern, label in checks:
        if re.search(pattern, source):
            issues.append(label)
    return issues


def detect_pine_runtime_blockers(source: str) -> list[str]:
    checks = [
        (r"\brequest\.security\s*\(", "request.security"),
        (r"\bstrategy\.exit\s*\(", "strategy.exit"),
        (r"\bfor\s+\w+\s*=", "for loops"),
        (r"\bswitch\b", "switch expressions"),
        (r"\b(var\s+)?(int|float|bool|string)\s+\w+\s*=", "typed variable declarations"),
        (r"\bsyminfo\.", "syminfo context"),
        (r"\btimeframe\.", "timeframe context"),
        (r"\bbarstate\.", "barstate context"),
        (r"\btime(close)?\s*\(", "time/session functions"),
        (r"\btimestamp\s*\(", "timestamp"),
        (r"\bta\.(atr|rsi|pivotlow|pivothigh|valuewhen)\s*\(", "advanced ta functions"),
        (r"\bmath\.", "math namespace"),
        (r"\bnz\s*\(", "nz"),
        (r"\bstr\.", "string namespace"),
        (r"\?\s*[^:]+:", "ternary expressions"),
        (r"\[[^\]]+\]", "historical indexing"),
        (r"=>", "custom functions"),
    ]
    issues: list[str] = []
    for pattern, label in checks:
        if re.search(pattern, source):
            issues.append(label)
    return issues


def explain_pine_runtime_failure(source: str, error: Exception) -> str:
    issues = detect_pine_compatibility_issues(source)
    if not issues:
        return str(error)
    issue_list = ", ".join(issues[:8])
    suffix = " and more" if len(issues) > 8 else ""
    return (
        "This Pine script was saved, but AlgoPine's local backtest engine does not support full Pine Script yet. "
        f"Unsupported constructs detected: {issue_list}{suffix}. "
        "You can keep the source in AlgoPine, but this script cannot be executed locally until those features are implemented."
    )


def execute_pine_program(program: PineProgram, bars: list[Bar], params: dict[str, Any]) -> dict[str, Any]:
    inputs = {**program.defaults, **params}
    closes = [bar.close for bar in bars]
    highs = [bar.high for bar in bars]
    lows = [bar.low for bar in bars]
    volumes = [bar.volume for bar in bars]
    opens = [bar.open for bar in bars]

    series_values: dict[str, list[Any]] = {
        "open": opens,
        "high": highs,
        "low": lows,
        "close": closes,
        "volume": volumes,
    }
    indicator_series: list[dict[str, Any]] = []
    action_flags: dict[str, list[bool]] = {
        "entry_long": [False] * len(bars),
        "exit_long": [False] * len(bars),
        "entry_short": [False] * len(bars),
        "exit_short": [False] * len(bars),
    }

    for name, expression in program.assignments:
        if expression.startswith("ta.ema("):
            source_name, length = parse_two_arg_ta(expression, "ta.ema")
            values = ema_series(series_values[source_name], int(resolve_literal(length, inputs)))
            series_values[name] = values
            indicator_series.append({"id": name, "label": name, "color": pick_color(len(indicator_series)), "values": values})
        elif expression.startswith("ta.sma("):
            source_name, length = parse_two_arg_ta(expression, "ta.sma")
            values = sma_series(series_values[source_name], int(resolve_literal(length, inputs)))
            series_values[name] = values
            indicator_series.append({"id": name, "label": name, "color": pick_color(len(indicator_series)), "values": values})
        elif expression.startswith("ta.crossover("):
            first, second = parse_two_arg_ta(expression, "ta.crossover")
            series_values[name] = crossover_series(series_values[first], series_values[second])
        elif expression.startswith("ta.crossunder("):
            first, second = parse_two_arg_ta(expression, "ta.crossunder")
            series_values[name] = crossunder_series(series_values[first], series_values[second])
        else:
            series_values[name] = eval_scalar_expression(expression, series_values, inputs)

    for action, condition, _body in program.actions:
        flags = evaluate_condition_series(condition, series_values, inputs)
        action_flags[action] = flags

    return {
        "indicator_series": indicator_series,
        "long_entries": action_flags["entry_long"],
        "long_exits": action_flags["exit_long"],
        "short_entries": action_flags["entry_short"],
        "short_exits": action_flags["exit_short"],
        "annotations": [],
    }


def parse_two_arg_ta(expression: str, prefix: str) -> tuple[str, str]:
    inner = expression[len(prefix) + 1 : -1]
    first, second = [part.strip() for part in inner.split(",", 1)]
    return first, second


def resolve_literal(token: str, inputs: dict[str, Any]) -> Any:
    if token in inputs:
        return inputs[token]
    try:
        return int(token)
    except ValueError:
        try:
            return float(token)
        except ValueError:
            return token.strip('"')


def eval_scalar_expression(expression: str, series_values: dict[str, list[Any]], inputs: dict[str, Any]) -> list[Any]:
    compiled = normalize_expression(expression)
    values: list[Any] = []
    for index in range(len(next(iter(series_values.values())))):
        env = {name: series[index] for name, series in series_values.items()}
        env.update(inputs)
        values.append(eval(compiled, {"__builtins__": {}}, env))
    return values


def evaluate_condition_series(expression: str, series_values: dict[str, list[Any]], inputs: dict[str, Any]) -> list[bool]:
    compiled = normalize_expression(expression)
    values: list[bool] = []
    for index in range(len(next(iter(series_values.values())))):
        env = {name: series[index] for name, series in series_values.items()}
        env.update(inputs)
        values.append(bool(eval(compiled, {"__builtins__": {}}, env)))
    return values


def normalize_expression(expression: str) -> str:
    normalized = expression.replace("true", "True").replace("false", "False")
    normalized = normalized.replace(" and ", " and ").replace(" or ", " or ")
    return normalized


def sma_series(values: list[float], length: int) -> list[float | None]:
    length = max(length, 1)
    result: list[float | None] = []
    running = 0.0
    for index, value in enumerate(values):
        running += value
        if index >= length:
            running -= values[index - length]
        result.append(running / length if index + 1 >= length else None)
    return result


def ema_series(values: list[float], length: int) -> list[float | None]:
    length = max(length, 1)
    result: list[float | None] = []
    multiplier = 2 / (length + 1)
    current: float | None = None
    for value in values:
        current = value if current is None else current + (value - current) * multiplier
        result.append(current)
    return result


def crossover_series(first: list[Any], second: list[Any]) -> list[bool]:
    result = [False]
    for index in range(1, len(first)):
        prev_a, prev_b = first[index - 1], second[index - 1]
        current_a, current_b = first[index], second[index]
        result.append(
            prev_a is not None
            and prev_b is not None
            and current_a is not None
            and current_b is not None
            and prev_a <= prev_b
            and current_a > current_b
        )
    return result


def crossunder_series(first: list[Any], second: list[Any]) -> list[bool]:
    result = [False]
    for index in range(1, len(first)):
        prev_a, prev_b = first[index - 1], second[index - 1]
        current_a, current_b = first[index], second[index]
        result.append(
            prev_a is not None
            and prev_b is not None
            and current_a is not None
            and current_b is not None
            and prev_a >= prev_b
            and current_a < current_b
        )
    return result


def pick_color(index: int) -> str:
    palette = ["#d1495b", "#2e6f95", "#d4a017", "#3d405b"]
    return palette[index % len(palette)]
