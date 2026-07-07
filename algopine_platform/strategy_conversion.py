from __future__ import annotations

import re
from dataclasses import dataclass

from .advanced_liquidity_strategy import is_advanced_liquidity_mtf_source
from .models import InputField, Language, StrategyRecord, StrategyVersionRecord
from .strategy_runtime import StrategyCompileError, analyze_pine_source, extract_strategy_name, parse_pine_program

GENERATED_PINE_WRAPPER_RE = re.compile(
    r'PINE_SOURCE\s*=\s*"""(?P<source>.*?)""".*?def\s+build_strategy\s*\(\s*\)\s*:\s*.*?compile_pine_strategy\s*\(\s*PINE_SOURCE\s*\)',
    re.DOTALL,
)


@dataclass
class ConvertedStrategy:
    language: Language
    source: str
    name: str
    description: str
    auto_generated: bool = True


def alternate_language(language: Language) -> Language:
    return "python" if language == "pine" else "pine"


def build_alternate_name(name: str, language: Language) -> str:
    suffix = "Python" if language == "python" else "Pine"
    if name.endswith(f" ({suffix})"):
        return name
    return f"{name} ({suffix})"


def convert_strategy_source(source: str, source_language: Language, strategy_name: str | None = None) -> ConvertedStrategy:
    target_language = alternate_language(source_language)
    if source_language == "pine":
        name = strategy_name or extract_strategy_name(source)
        if is_advanced_liquidity_mtf_source(source):
            analysis = analyze_pine_source(source)
            return ConvertedStrategy(
                language="python",
                source=convert_advanced_pine_to_native_python(name, analysis.input_schema, analysis.defaults),
                name=build_alternate_name(name, "python"),
                description="Auto-generated native Python translation for the supported advanced Pine strategy family.",
            )
        return ConvertedStrategy(
            language="python",
            source=convert_pine_to_native_python(source, name),
            name=build_alternate_name(name, "python"),
            description="Auto-generated native Python conversion for the uploaded Pine strategy.",
        )
    name = strategy_name or extract_python_strategy_name(source)
    return ConvertedStrategy(
        language="pine",
        source=convert_python_to_pine_subset(source, name),
        name=build_alternate_name(name, "pine"),
        description="Auto-generated Pine subset conversion for the uploaded Python strategy.",
    )


def convert_pine_to_python_wrapper(source: str) -> str:
    escaped_source = source.replace('"""', '\\"\\"\\"')
    return f'''from algopine_platform.strategy_runtime import compile_pine_strategy

PINE_SOURCE = """{escaped_source}"""


def build_strategy():
    return compile_pine_strategy(PINE_SOURCE)
'''


def convert_pine_to_native_python(source: str, strategy_name: str) -> str:
    program = parse_pine_program(source)
    field_names = {field.name for field in program.schema}
    assignments: list[str] = []
    indicator_series: list[str] = []
    for name, expression in program.assignments:
        if expression.startswith("ta.ema("):
            left, right = split_ta_args(expression, "ta.ema")
            assignments.append(f"        {name} = ema({python_series_ref(left)}, {python_length_ref(right, field_names)})")
            indicator_series.append(f'                {{"id": "{name}", "label": "{name}", "color": "#22ab94", "values": {name}}},')
        elif expression.startswith("ta.sma("):
            left, right = split_ta_args(expression, "ta.sma")
            assignments.append(f"        {name} = sma({python_series_ref(left)}, {python_length_ref(right, field_names)})")
            indicator_series.append(f'                {{"id": "{name}", "label": "{name}", "color": "#2962ff", "values": {name}}},')
        elif expression.startswith("ta.crossover("):
            left, right = split_ta_args(expression, "ta.crossover")
            assignments.append(f"        {name} = crossover({left}, {right})")
        elif expression.startswith("ta.crossunder("):
            left, right = split_ta_args(expression, "ta.crossunder")
            assignments.append(f"        {name} = crossunder({left}, {right})")
        else:
            raise StrategyCompileError("Native Pine-to-Python conversion currently supports ta.ema/ta.sma and crossover/crossunder assignments only.")

    action_map = {
        "entry_long": "long_entries",
        "exit_long": "long_exits",
        "entry_short": "short_entries",
        "exit_short": "short_exits",
    }
    action_series: dict[str, str] = {}
    for action, condition, _body in program.actions:
        action_series[action_map[action]] = python_condition_ref(condition)

    schema_lines = "\n".join(render_input_field(field) for field in program.schema)
    assignment_block = "\n".join(assignments)
    indicator_block = "\n".join(indicator_series) if indicator_series else ""
    return f'''from algopine_platform.models import InputField
from algopine_platform.runtime_api import StrategyDefinition, ema, sma, crossover, crossunder


def build_strategy():
    schema = [
{schema_lines}
    ]

    def run(bars, params):
        closes = [bar.close for bar in bars]
        opens = [bar.open for bar in bars]
        highs = [bar.high for bar in bars]
        lows = [bar.low for bar in bars]
        volumes = [bar.volume for bar in bars]
{assignment_block}
        return {{
            "indicator_series": [
{indicator_block}
            ],
            "long_entries": {action_series.get("long_entries", "[False] * len(bars)")},
            "long_exits": {action_series.get("long_exits", "[False] * len(bars)")},
            "short_entries": {action_series.get("short_entries", "[False] * len(bars)")},
            "short_exits": {action_series.get("short_exits", "[False] * len(bars)")},
            "annotations": [],
        }}

    return StrategyDefinition(
        name="{strategy_name}",
        description="Auto-generated native Python conversion from Pine subset.",
        input_schema=schema,
        run=run,
    )
'''


def convert_advanced_pine_to_native_python(name: str, input_schema: list[InputField], defaults: dict[str, object]) -> str:
    schema_lines = "\n".join(render_input_field(field) for field in input_schema)
    return f'''from algopine_platform.advanced_liquidity_strategy import build_advanced_liquidity_strategy
from algopine_platform.models import InputField


def build_strategy():
    schema = [
{schema_lines}
    ]
    defaults = {repr(defaults)}
    return build_advanced_liquidity_strategy(
        name="{name}",
        input_schema=schema,
        defaults=defaults,
    )
'''


def convert_python_to_pine_subset(source: str, strategy_name: str) -> str:
    fields = extract_python_input_fields(source)
    if not fields:
        raise StrategyCompileError("Auto-conversion to Pine requires Python strategies that declare InputField schema entries.")
    assignments = extract_python_series_assignments(source, fields)
    if not assignments:
        raise StrategyCompileError("Auto-conversion to Pine currently supports Python strategies using ema()/sma() series assignments.")
    return_map = extract_python_return_map(source)
    if not return_map:
        raise StrategyCompileError("Auto-conversion to Pine could not read long_entries/short_entries from the Python strategy return payload.")

    input_lines = []
    input_aliases: dict[str, str] = {}
    for field in fields:
        alias = f"{field.name}_input"
        input_aliases[field.name] = alias
        if field.type == "int":
            input_lines.append(f'{alias} = input.int({int(field.default)}, "{field.label}")')
        elif field.type == "float":
            input_lines.append(f'{alias} = input.float({float(field.default)}, "{field.label}")')
        elif field.type == "bool":
            input_lines.append(f'{alias} = input.bool({"true" if bool(field.default) else "false"}, "{field.label}")')
        else:
            input_lines.append(f'{alias} = input.string("{str(field.default)}", "{field.label}")')

    generated_names: dict[str, str] = {}
    assignment_lines = []
    plot_lines = []
    for assignment in assignments:
        target_name = assignment.target if assignment.target not in input_aliases else f"{assignment.target}_series"
        generated_names[assignment.target] = target_name
        alias = input_aliases.get(assignment.param_name, assignment.param_name)
        assignment_lines.append(f"{target_name} = ta.{assignment.function}(close, {alias})")

    for plot in extract_python_indicator_plots(source):
        var_name = generated_names.get(plot["values_name"], plot["values_name"])
        plot_lines.append(f'plot({var_name}, "{plot["label"]}", color={plot["color"]})')

    event_lines = []
    event_specs = [
        ("long_entries", "Long", "strategy.long", "strategy.entry"),
        ("short_entries", "Short", "strategy.short", "strategy.entry"),
        ("long_exits", "Long", "", "strategy.close"),
        ("short_exits", "Short", "", "strategy.close"),
    ]
    for key, order_name, direction, action in event_specs:
        event = return_map.get(key)
        if not event:
            continue
        left = generated_names.get(event["left"], event["left"])
        right = generated_names.get(event["right"], event["right"])
        condition = f"ta.{event['function']}({left}, {right})"
        event_lines.append(f"if {condition}")
        if action == "strategy.entry":
            event_lines.append(f'    strategy.entry("{order_name}", {direction})')
        else:
            event_lines.append(f'    strategy.close("{order_name}")')

    if not plot_lines:
        plot_lines = [f'plot({generated_names[assignment.target]}, "{assignment.target}")' for assignment in assignments]

    body = "\n".join(input_lines + [""] + assignment_lines + [""] + event_lines + [""] + plot_lines)
    return f'''//@version=5
strategy("{strategy_name}", overlay=true)

{body}
'''


def extract_python_strategy_name(source: str) -> str:
    match = re.search(r'name\s*=\s*["\']([^"\']+)["\']', source)
    return match.group(1) if match else "Python Strategy"


def extract_python_input_fields(source: str) -> list[InputField]:
    pattern = re.compile(
        r'InputField\(\s*name\s*=\s*["\'](?P<name>[^"\']+)["\']\s*,\s*label\s*=\s*["\'](?P<label>[^"\']+)["\']\s*,\s*type\s*=\s*["\'](?P<type>[^"\']+)["\']\s*,\s*default\s*=\s*(?P<default>[^)\n]+)\)',
        re.MULTILINE,
    )
    fields: list[InputField] = []
    for match in pattern.finditer(source):
        field_type = match.group("type")
        default_token = match.group("default").strip().rstrip(",")
        if field_type == "int":
            default = int(float(default_token))
        elif field_type == "float":
            default = float(default_token)
        elif field_type == "bool":
            default = default_token == "True"
        else:
            default = default_token.strip('"').strip("'")
        fields.append(
            InputField(
                name=match.group("name"),
                label=match.group("label"),
                type=field_type,  # type: ignore[arg-type]
                default=default,
            )
        )
    return fields


@dataclass
class PythonSeriesAssignment:
    target: str
    function: str
    param_name: str


def extract_python_series_assignments(source: str, fields: list[InputField]) -> list[PythonSeriesAssignment]:
    known_fields = {field.name for field in fields}
    pattern = re.compile(
        r'(?P<target>\w+)\s*=\s*(?P<fn>ema|sma)\(\s*closes\s*,\s*int\(params\[(?P<quote>["\'])(?P<param>[^"\']+)(?P=quote)\]\)\s*\)',
    )
    assignments: list[PythonSeriesAssignment] = []
    for match in pattern.finditer(source):
        param_name = match.group("param")
        if param_name not in known_fields:
            continue
        assignments.append(
            PythonSeriesAssignment(
                target=match.group("target"),
                function=match.group("fn"),
                param_name=param_name,
            )
        )
    return assignments


def extract_python_return_map(source: str) -> dict[str, dict[str, str]]:
    pattern = re.compile(
        r'["\'](?P<key>long_entries|long_exits|short_entries|short_exits)["\']\s*:\s*(?P<fn>crossover|crossunder)\(\s*(?P<left>\w+)\s*,\s*(?P<right>\w+)\s*\)',
    )
    return {
        match.group("key"): {
            "function": match.group("fn"),
            "left": match.group("left"),
            "right": match.group("right"),
        }
        for match in pattern.finditer(source)
    }


def extract_python_indicator_plots(source: str) -> list[dict[str, str]]:
    pattern = re.compile(
        r'\{\s*"id":\s*"(?P<id>[^"]+)",\s*"label":\s*"(?P<label>[^"]+)",\s*"color":\s*"(?P<color>#[0-9a-fA-F]{6})",\s*"values":\s*(?P<values_name>\w+)\s*\}',
    )
    color_map = {
        "#22ab94": "color.teal",
        "#2962ff": "color.blue",
        "#d1495b": "color.red",
        "#2e6f95": "color.aqua",
    }
    plots: list[dict[str, str]] = []
    for match in pattern.finditer(source):
        plots.append(
            {
                "id": match.group("id"),
                "label": match.group("label"),
                "values_name": match.group("values_name"),
                "color": color_map.get(match.group("color"), "color.orange"),
            }
        )
    return plots


def split_ta_args(expression: str, prefix: str) -> tuple[str, str]:
    inner = expression[len(prefix) + 1 : -1]
    left, right = [part.strip() for part in inner.split(",", 1)]
    return left, right


def python_series_ref(token: str) -> str:
    mapping = {
        "close": "closes",
        "open": "opens",
        "high": "highs",
        "low": "lows",
        "volume": "volumes",
    }
    return mapping.get(token.strip(), token.strip())


def python_length_ref(token: str, field_names: set[str]) -> str:
    clean = token.strip()
    if clean in field_names:
        return f'int(params["{clean}"])'
    try:
        return str(int(float(clean)))
    except ValueError:
        return clean


def python_condition_ref(condition: str) -> str:
    return condition.strip()


def render_input_field(field: InputField) -> str:
    return (
        f'        InputField(name="{field.name}", label="{field.label}", '
        f'type="{field.type}", default={repr(field.default)}),'
    )


def ensure_alternate_name(primary: StrategyRecord, language: Language) -> str:
    return build_alternate_name(primary.name, language)


def unwrap_generated_pine_python_wrapper(source: str) -> str | None:
    match = GENERATED_PINE_WRAPPER_RE.search(source)
    if not match:
        return None
    return match.group("source").replace('\\"\\"\\"', '"""')
