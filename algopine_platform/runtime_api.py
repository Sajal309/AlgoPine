from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from .models import InputField


@dataclass
class Bar:
    timestamp: str
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    source: str = ""


@dataclass
class StrategyDefinition:
    name: str
    input_schema: list[InputField]
    run: Callable[[list[Bar], dict[str, Any]], dict[str, Any]]
    description: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


def sma(values: list[float], length: int) -> list[float | None]:
    result: list[float | None] = []
    window = max(int(length), 1)
    running = 0.0
    for index, value in enumerate(values):
        running += value
        if index >= window:
            running -= values[index - window]
        if index + 1 < window:
            result.append(None)
        else:
            result.append(running / window)
    return result


def ema(values: list[float], length: int) -> list[float | None]:
    result: list[float | None] = []
    window = max(int(length), 1)
    multiplier = 2 / (window + 1)
    current: float | None = None
    for value in values:
        current = value if current is None else (value - current) * multiplier + current
        result.append(current)
    return result


def crossover(first: list[float | None], second: list[float | None]) -> list[bool]:
    result: list[bool] = []
    prev_a = None
    prev_b = None
    for current_a, current_b in zip(first, second):
        crossed = (
            prev_a is not None
            and prev_b is not None
            and current_a is not None
            and current_b is not None
            and prev_a <= prev_b
            and current_a > current_b
        )
        result.append(bool(crossed))
        prev_a = current_a
        prev_b = current_b
    return result


def crossunder(first: list[float | None], second: list[float | None]) -> list[bool]:
    result: list[bool] = []
    prev_a = None
    prev_b = None
    for current_a, current_b in zip(first, second):
        crossed = (
            prev_a is not None
            and prev_b is not None
            and current_a is not None
            and current_b is not None
            and prev_a >= prev_b
            and current_a < current_b
        )
        result.append(bool(crossed))
        prev_a = current_a
        prev_b = current_b
    return result

