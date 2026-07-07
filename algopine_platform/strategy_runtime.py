from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

from .advanced_liquidity_strategy import build_advanced_liquidity_strategy, is_advanced_liquidity_mtf_source
from .models import IndicatorVersionRecord, InputField, StrategyVersionRecord
from .runtime_api import Bar, StrategyDefinition


class StrategyCompileError(ValueError):
    pass


def compile_strategy(version: StrategyVersionRecord) -> StrategyDefinition:
    if version.source.lstrip().startswith("//@version") or version.source.lstrip().startswith("strategy("):
        return compile_pine_strategy(version.source)
    return compile_python_strategy(version.source)


def compile_python_strategy(source: str) -> StrategyDefinition:
    from .strategy_conversion import unwrap_generated_pine_python_wrapper

    wrapped_pine_source = unwrap_generated_pine_python_wrapper(source)
    if wrapped_pine_source is not None:
        if is_advanced_liquidity_mtf_source(wrapped_pine_source):
            analysis = analyze_pine_source(wrapped_pine_source)
            return build_advanced_liquidity_strategy(
                name=analysis.name,
                input_schema=analysis.input_schema,
                defaults=analysis.defaults,
            )
        blockers = detect_pine_runtime_blockers(wrapped_pine_source)
        if blockers:
            raise StrategyCompileError(
                "This Python version is an auto-generated mirror of a Pine strategy. "
                "The underlying Pine source still depends on TradingView-only runtime features, "
                "so AlgoPine cannot backtest it locally as Python yet. "
                f"Detected blockers: {', '.join(blockers[:8])}"
                + (" and more" if len(blockers) > 8 else "")
            )
        return compile_pine_strategy(wrapped_pine_source)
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
    source_class: str
    strategy_engine: str
    pine_runnable: bool
    python_runnable: bool
    tradingview_runnable: bool
    preferred_engine: str
    compatibility_issues: list[str]


@dataclass
class PinePlot:
    expression: str
    label: str
    color: str


@dataclass
class PineIndicatorProgram:
    name: str
    schema: list[InputField]
    defaults: dict[str, Any]
    assignments: list[tuple[str, str]]
    plots: list[PinePlot]
    hlines: list[dict[str, Any]]


def compile_indicator(version: IndicatorVersionRecord) -> StrategyDefinition:
    return compile_pine_indicator(version.source)


def compile_pine_strategy(source: str) -> StrategyDefinition:
    if is_advanced_liquidity_mtf_source(source):
        analysis = analyze_pine_source(source)
        return build_advanced_liquidity_strategy(
            name=analysis.name,
            input_schema=analysis.input_schema,
            defaults=analysis.defaults,
        )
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


def compile_pine_indicator(source: str) -> StrategyDefinition:
    name = extract_indicator_name(source)
    normalized_name = name.strip().lower()

    if "time weighted average price" in normalized_name or "twap" in normalized_name:
        schema = [
            InputField(name="anchor", label="Anchor Period", type="string", default="1D"),
            InputField(name="offset", label="Offset", type="int", default=0),
        ]

        def run_twap(bars: list[Bar], params: dict[str, Any]) -> dict[str, Any]:
            from datetime import datetime
            twap_values = []
            current_prices = 0.0
            current_count = 0
            last_date = None

            for bar in bars:
                bar_date = datetime.fromisoformat(str(bar.timestamp)).date()
                if last_date is None or bar_date != last_date:
                    current_prices = 0.0
                    current_count = 0
                    last_date = bar_date

                ohlc4 = (bar.open + bar.high + bar.low + bar.close) / 4
                current_prices += ohlc4
                current_count += 1
                twap_values.append(current_prices / current_count)

            return {
                "indicator_series": [
                    {
                        "id": "twap",
                        "label": "TWAP",
                        "color": "#dd7a28",
                        "values": twap_values
                    }
                ],
                "long_entries": [False] * len(bars),
                "long_exits": [False] * len(bars),
                "short_entries": [False] * len(bars),
                "short_exits": [False] * len(bars),
                "annotations": []
            }

        return StrategyDefinition(
            name=name,
            description="Compiled Pine subset indicator.",
            input_schema=schema,
            run=run_twap,
            metadata={"script_type": "indicator"},
        )

    if "bollinger bands" in normalized_name:
        schema = [
            InputField(name="length", label="Length", type="int", default=20),
            InputField(name="mult", label="Std Dev", type="float", default=2.0),
        ]

        def run_bb(bars: list[Bar], params: dict[str, Any]) -> dict[str, Any]:
            import math
            length = int(params.get("length", 20))
            mult = float(params.get("mult", 2.0))

            closes = [bar.close for bar in bars]
            basis_values = []
            upper_values = []
            lower_values = []

            for i in range(len(closes)):
                if i + 1 < length:
                    basis_values.append(None)
                    upper_values.append(None)
                    lower_values.append(None)
                    continue

                chunk = closes[i - length + 1 : i + 1]
                basis = sum(chunk) / length
                variance = sum((x - basis) ** 2 for x in chunk) / length
                dev = math.sqrt(variance) * mult
                basis_values.append(basis)
                upper_values.append(basis + dev)
                lower_values.append(basis - dev)

            return {
                "indicator_series": [
                    {"id": "basis", "label": "Basis", "color": "#ff9800", "values": basis_values},
                    {"id": "upper-band", "label": "Upper Band", "color": "#2962ff", "values": upper_values},
                    {"id": "lower-band", "label": "Lower Band", "color": "#9c27b0", "values": lower_values},
                ],
                "long_entries": [False] * len(bars),
                "long_exits": [False] * len(bars),
                "short_entries": [False] * len(bars),
                "short_exits": [False] * len(bars),
                "annotations": []
            }

        return StrategyDefinition(
            name=name,
            description="Compiled Pine subset indicator.",
            input_schema=schema,
            run=run_bb,
            metadata={"script_type": "indicator"},
        )

    if "supertrend" in normalized_name:
        schema = [
            InputField(name="factor", label="ATR Length", type="int", default=10),
            InputField(name="multiplier", label="Factor", type="float", default=3.0),
        ]

        def run_supertrend(bars: list[Bar], params: dict[str, Any]) -> dict[str, Any]:
            import math
            length = int(params.get("factor", 10))
            multiplier = float(params.get("multiplier", 3.0))

            highs = [bar.high for bar in bars]
            lows = [bar.low for bar in bars]
            closes = [bar.close for bar in bars]

            tr = []
            prev_close = None
            for h, l, c in zip(highs, lows, closes, strict=False):
                if prev_close is None:
                    tr.append(h - l)
                else:
                    tr.append(max(h - l, abs(h - prev_close), abs(l - prev_close)))
                prev_close = c

            atr = []
            alpha = 2 / (length + 1)
            current_atr = None
            for val in tr:
                current_atr = val if current_atr is None else current_atr + (val - current_atr) * alpha
                atr.append(current_atr)

            supertrend_values = []
            prev_final_ub = 0.0
            prev_final_lb = 0.0
            prev_supertrend = 0.0

            for i in range(len(bars)):
                if i < length:
                    supertrend_values.append(None)
                    continue

                hl2 = (highs[i] + lows[i]) / 2
                basic_ub = hl2 + multiplier * atr[i]
                basic_lb = hl2 - multiplier * atr[i]

                if i == length:
                    final_ub = basic_ub
                    final_lb = basic_lb
                    supertrend = final_ub
                else:
                    prev_close_val = closes[i - 1]

                    if basic_ub < prev_final_ub or prev_close_val > prev_final_ub:
                        final_ub = basic_ub
                    else:
                        final_ub = prev_final_ub

                    if basic_lb > prev_final_lb or prev_close_val < prev_final_lb:
                        final_lb = basic_lb
                    else:
                        final_lb = prev_final_lb

                    if prev_supertrend == prev_final_ub:
                        supertrend = final_lb if closes[i] > final_ub else final_ub
                    else:
                        supertrend = final_ub if closes[i] < final_lb else final_lb

                supertrend_values.append(supertrend)
                prev_final_ub = final_ub
                prev_final_lb = final_lb
                prev_supertrend = supertrend

            return {
                "indicator_series": [
                    {"id": "supertrend", "label": "Supertrend", "color": "#00ff00", "values": supertrend_values}
                ],
                "long_entries": [False] * len(bars),
                "long_exits": [False] * len(bars),
                "short_entries": [False] * len(bars),
                "short_exits": [False] * len(bars),
                "annotations": []
            }

        return StrategyDefinition(
            name=name,
            description="Compiled Pine subset indicator.",
            input_schema=schema,
            run=run_supertrend,
            metadata={"script_type": "indicator"},
        )

    blockers = detect_pine_indicator_runtime_blockers(source)
    if blockers:
        raise StrategyCompileError(
            "AlgoPine's local Pine indicator engine cannot execute this indicator yet. "
            f"Unsupported runtime features detected: {', '.join(blockers[:8])}"
            + (" and more" if len(blockers) > 8 else "")
        )
    program = parse_pine_indicator_program(source)

    def run(bars: list[Bar], params: dict[str, Any]) -> dict[str, Any]:
        return execute_pine_indicator_program(program, bars, params)

    return StrategyDefinition(
        name=program.name,
        description="Compiled Pine subset indicator.",
        input_schema=program.schema,
        run=run,
        metadata={"script_type": "indicator"},
    )


def analyze_pine_source(source: str) -> PineAnalysis:
    input_schema, defaults = extract_pine_inputs(source)
    name = extract_indicator_name(source) if re.search(r"\b(?:indicator|study)\s*\(", source) else extract_strategy_name(source)
    source_class, strategy_engine, pine_runnable, python_runnable, tradingview_runnable, preferred_engine = classify_pine_strategy_source(source)
    return PineAnalysis(
        name=name,
        input_schema=input_schema,
        defaults=defaults,
        source_class=source_class,
        strategy_engine=strategy_engine,
        pine_runnable=pine_runnable,
        python_runnable=python_runnable,
        tradingview_runnable=tradingview_runnable,
        preferred_engine=preferred_engine,
        compatibility_issues=detect_pine_compatibility_issues(source),
    )


def classify_pine_strategy_source(source: str) -> tuple[str, str, bool, bool, bool, str]:
    if is_advanced_liquidity_mtf_source(source):
        return (
            "advanced_liquidity_mtf",
            "local_pine_advanced",
            True,
            True,
            True,
            "local_pine_advanced",
        )
    blockers = detect_pine_runtime_blockers(source)
    if blockers:
        return (
            "remote_only",
            "tradingview_remote",
            True,
            False,
            True,
            "tradingview_remote",
        )
    return (
        "subset",
        "local_pine_subset",
        True,
        True,
        False,
        "local_pine_subset",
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


def parse_pine_indicator_program(source: str) -> PineIndicatorProgram:
    lines = [line.rstrip() for line in source.splitlines() if line.strip() and not line.strip().startswith("//")]
    schema: list[InputField] = []
    defaults: dict[str, Any] = {}
    assignments: list[tuple[str, str]] = []
    plots: list[PinePlot] = []
    hlines: list[dict[str, Any]] = []
    indicator_name = extract_indicator_name(source)
    for raw in lines:
        line = raw.strip()
        if line.startswith("indicator(") or line.startswith("study("):
            continue
        if "input." in line:
            field = parse_input_line(line)
            schema.append(field)
            defaults[field.name] = field.default
            continue
        if line.startswith("plot("):
            plots.append(parse_plot_line(line))
            continue
        if line.startswith("hline("):
            hlines.append(parse_hline_line(line))
            continue
        if "=" in line and not line.startswith("strategy."):
            left, right = line.split("=", 1)
            assignments.append((left.strip(), right.strip()))
    if not plots and not hlines:
        raise StrategyCompileError("Pine indicator subset compiler requires plot() or hline() output.")
    return PineIndicatorProgram(indicator_name, schema, defaults, assignments, plots, hlines)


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


def extract_indicator_name(source: str) -> str:
    match = re.search(r'(?:indicator|study)\s*\(\s*(?:title\s*=\s*)?[\"\']([^\"\']+)[\"\']', source, re.DOTALL)
    return match.group(1) if match else "Pine Indicator"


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


def detect_pine_indicator_runtime_blockers(source: str) -> list[str]:
    checks = [
        (r"\brequest\.security\s*\(", "request.security"),
        (r"\bfor\s+\w+\s*=", "for loops"),
        (r"\bswitch\b", "switch expressions"),
        (r"\b(var\s+)?(int|float|bool|string)\s+\w+\s*=", "typed variable declarations"),
        (r"\bsyminfo\.", "syminfo context"),
        (r"\btimeframe\.", "timeframe context"),
        (r"\bbarstate\.", "barstate context"),
        (r"\btime(close)?\s*\(", "time/session functions"),
        (r"\btimestamp\s*\(", "timestamp"),
        (r"\bta\.(pivotlow|pivothigh|valuewhen|supertrend)\s*\(", "advanced ta functions"),
        (r"\bnz\s*\(", "nz"),
        (r"\bstr\.", "string namespace"),
        (r"\?\s*[^:]+:", "ternary expressions"),
        (r"\[[^\]]+\]", "historical indexing"),
        (r"=>", "custom functions"),
        (r"\b(fill|line|box|label|table|plotshape|plotchar|bgcolor)\s*\(", "drawing APIs"),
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


def explain_pine_indicator_runtime_failure(source: str, error: Exception) -> str:
    issues = detect_pine_compatibility_issues(source)
    if not issues:
        return str(error)
    issue_list = ", ".join(issues[:8])
    suffix = " and more" if len(issues) > 8 else ""
    return (
        "This Pine indicator cannot be added to the working indicator list because AlgoPine's local indicator engine does not support every Pine feature yet. "
        f"Unsupported constructs detected: {issue_list}{suffix}. "
        "It can be supported only after those runtime features are implemented."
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


def execute_pine_indicator_program(program: PineIndicatorProgram, bars: list[Bar], params: dict[str, Any]) -> dict[str, Any]:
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
        "hlc3": [(high + low + close) / 3 for high, low, close in zip(highs, lows, closes, strict=False)],
    }
    indicator_series: list[dict[str, Any]] = []

    for name, expression in program.assignments:
        if expression.startswith("ta.ema("):
            source_name, length = parse_two_arg_ta(expression, "ta.ema")
            series_values[name] = ema_series(series_values[source_name], int(resolve_literal(length, inputs)))
        elif expression.startswith("ta.sma("):
            source_name, length = parse_two_arg_ta(expression, "ta.sma")
            series_values[name] = sma_series(series_values[source_name], int(resolve_literal(length, inputs)))
        elif expression.startswith("ta.rsi("):
            source_name, length = parse_two_arg_ta(expression, "ta.rsi")
            series_values[name] = rsi_series(series_values[source_name], int(resolve_literal(length, inputs)))
        elif expression.startswith("ta.atr("):
            inner = expression[len("ta.atr(") : -1].strip()
            series_values[name] = atr_series(highs, lows, closes, int(resolve_literal(inner, inputs)))
        elif expression.startswith("ta.stdev("):
            source_name, length = parse_two_arg_ta(expression, "ta.stdev")
            series_values[name] = stdev_series(series_values[source_name], int(resolve_literal(length, inputs)))
        elif expression.startswith("ta.vwap("):
            inner = expression[len("ta.vwap(") : -1].strip()
            source_values = series_values.get(inner, series_values["close"])
            series_values[name] = vwap_series(source_values, volumes)
        else:
            series_values[name] = eval_scalar_expression(expression, series_values, inputs)

    for plot in program.plots:
        values = resolve_plot_expression(plot.expression, series_values, inputs)
        indicator_series.append(
            {"id": slugify(plot.label), "label": plot.label, "color": plot.color, "values": values}
        )
    return {
        "indicator_series": indicator_series,
        "long_entries": [False] * len(bars),
        "long_exits": [False] * len(bars),
        "short_entries": [False] * len(bars),
        "short_exits": [False] * len(bars),
        "annotations": program.hlines,
    }


def parse_two_arg_ta(expression: str, prefix: str) -> tuple[str, str]:
    inner = expression[len(prefix) + 1 : -1]
    first, second = [part.strip() for part in inner.split(",", 1)]
    return first, second


def resolve_literal(token: str, inputs: dict[str, Any]) -> Any:
    token = token.strip()
    if token in inputs:
        return inputs[token]
    if token == "hlc3":
        return token
    if token == "na":
        return None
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
        env["na"] = None
        env["math"] = math
        env.update(inputs)
        values.append(eval(compiled, {"__builtins__": {}}, env))
    return values


def evaluate_condition_series(expression: str, series_values: dict[str, list[Any]], inputs: dict[str, Any]) -> list[bool]:
    if expression.startswith("ta.crossover("):
        first, second = parse_two_arg_ta(expression, "ta.crossover")
        return crossover_series(series_values[first], series_values[second])
    if expression.startswith("ta.crossunder("):
        first, second = parse_two_arg_ta(expression, "ta.crossunder")
        return crossunder_series(series_values[first], series_values[second])

    compiled = normalize_expression(expression)
    values: list[bool] = []
    for index in range(len(next(iter(series_values.values())))):
        env = {name: series[index] for name, series in series_values.items()}
        env["na"] = None
        env["math"] = math
        env.update(inputs)
        try:
            values.append(bool(eval(compiled, {"__builtins__": {}}, env)))
        except TypeError:
            values.append(False)
    return values


def normalize_expression(expression: str) -> str:
    normalized = expression.replace("true", "True").replace("false", "False")
    normalized = normalized.replace(" and ", " and ").replace(" or ", " or ")
    return normalized


def parse_plot_line(line: str) -> PinePlot:
    raw_args = line[len("plot(") : -1]
    parts = split_top_level_args(raw_args)
    if not parts:
        raise StrategyCompileError(f"Unsupported Pine plot line: {line}")
    expression = parts[0]
    label = strip_quotes(parts[1]) if len(parts) > 1 and not parts[1].startswith("color=") else expression
    color = "#2962ff"
    for part in parts[2:]:
        if part.startswith("color="):
            color = parse_color(part.split("=", 1)[1].strip())
    return PinePlot(expression=expression, label=label, color=color)


def parse_hline_line(line: str) -> dict[str, Any]:
    raw_args = line[len("hline(") : -1]
    parts = split_top_level_args(raw_args)
    if not parts:
        raise StrategyCompileError(f"Unsupported Pine hline line: {line}")
    value = resolve_literal(parts[0], {})
    label = strip_quotes(parts[1]) if len(parts) > 1 and not parts[1].startswith("color=") else "Level"
    color = "#5d6677"
    for part in parts[2:]:
        if part.startswith("color="):
            color = parse_color(part.split("=", 1)[1].strip())
    return {"label": label, "value": value, "color": color}


def strip_quotes(value: str) -> str:
    return value.strip().strip('"').strip("'")


def parse_color(token: str) -> str:
    colors = {
        "color.red": "#f23645",
        "color.green": "#22ab94",
        "color.blue": "#2962ff",
        "color.purple": "#9c27b0",
        "color.orange": "#ff9800",
        "color.yellow": "#fdd835",
        "color.aqua": "#26c6da",
        "color.teal": "#089981",
        "color.lime": "#8bc34a",
        "color.white": "#ffffff",
        "color.gray": "#6b7280",
        "color.silver": "#94a3b8",
    }
    return colors.get(token, token.strip('"'))


def resolve_plot_expression(expression: str, series_values: dict[str, list[Any]], inputs: dict[str, Any]) -> list[Any]:
    token = expression.strip()
    if token in series_values:
        return series_values[token]
    literal = resolve_literal(token, inputs)
    if isinstance(literal, (int, float)):
        length = len(next(iter(series_values.values())))
        return [float(literal)] * length
    return eval_scalar_expression(token, series_values, inputs)


def slugify(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") or "series"


def rsi_series(values: list[float], length: int) -> list[float | None]:
    window = max(int(length), 1)
    results: list[float | None] = [None]
    gains: list[float] = []
    losses: list[float] = []
    avg_gain: float | None = None
    avg_loss: float | None = None
    for index in range(1, len(values)):
        change = values[index] - values[index - 1]
        gain = max(change, 0.0)
        loss = max(-change, 0.0)
        gains.append(gain)
        losses.append(loss)
        if index < window:
            results.append(None)
            continue
        if avg_gain is None or avg_loss is None:
            avg_gain = sum(gains[-window:]) / window
            avg_loss = sum(losses[-window:]) / window
        else:
            avg_gain = ((avg_gain * (window - 1)) + gain) / window
            avg_loss = ((avg_loss * (window - 1)) + loss) / window
        if avg_loss == 0:
            results.append(100.0)
            continue
        rs = avg_gain / avg_loss
        results.append(100 - (100 / (1 + rs)))
    return results


def true_range_series(highs: list[float], lows: list[float], closes: list[float]) -> list[float]:
    results: list[float] = []
    previous_close: float | None = None
    for high, low, close in zip(highs, lows, closes, strict=False):
        if previous_close is None:
            results.append(high - low)
        else:
            results.append(max(high - low, abs(high - previous_close), abs(low - previous_close)))
        previous_close = close
    return results


def atr_series(highs: list[float], lows: list[float], closes: list[float], length: int) -> list[float | None]:
    return ema_series(true_range_series(highs, lows, closes), length)


def stdev_series(values: list[float | None], length: int) -> list[float | None]:
    result: list[float | None] = []
    window = max(int(length), 1)
    numeric_values = [0.0 if value is None else float(value) for value in values]
    for index in range(len(numeric_values)):
        if index + 1 < window:
            result.append(None)
            continue
        chunk = numeric_values[index - window + 1 : index + 1]
        mean = sum(chunk) / window
        variance = sum((item - mean) ** 2 for item in chunk) / window
        result.append(math.sqrt(variance))
    return result


def vwap_series(source: list[float | None], volumes: list[float]) -> list[float | None]:
    cumulative_pv = 0.0
    cumulative_volume = 0.0
    result: list[float | None] = []
    for price, volume in zip(source, volumes, strict=False):
        if price is None:
            result.append(None)
            continue
        cumulative_pv += float(price) * float(volume)
        cumulative_volume += float(volume)
        result.append((cumulative_pv / cumulative_volume) if cumulative_volume else None)
    return result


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
