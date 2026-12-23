from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Callable
from itertools import pairwise


def dedupe_sorted(values: list[float] | tuple[float, ...]) -> list[float]:
    result: list[float] = []
    for value in sorted(float(item) for item in values):
        if not math.isfinite(value):
            continue
        if not result or value > result[-1]:
            result.append(value)
    return result


def interior_breaks(breaks: list[float], minimum: float, maximum: float) -> list[float]:
    """Descarta cortes fuera del rango de datos para evitar clases vacías."""
    return dedupe_sorted([item for item in breaks if minimum < item < maximum])


def equal_breaks(minimum: float, maximum: float, classes: int) -> list[float]:
    if classes < 2 or maximum <= minimum:
        return []
    span = maximum - minimum
    breaks = [minimum + span * index / classes for index in range(1, classes)]
    return interior_breaks(breaks, minimum, maximum)


def quantile_breaks(quantiles: list[float], minimum: float, maximum: float) -> list[float]:
    return interior_breaks([float(item) for item in quantiles], minimum, maximum)


def stddev_breaks(
    minimum: float,
    maximum: float,
    mean: float,
    stddev: float,
    classes: int,
) -> list[float]:
    if classes < 2 or maximum <= minimum or stddev <= 0 or not math.isfinite(stddev):
        return []
    breaks = [
        mean + (index - classes / 2.0) * stddev for index in range(1, classes)
    ]
    return interior_breaks(breaks, minimum, maximum)


def validate_manual_breaks(
    breaks: tuple[float, ...] | list[float], minimum: float, maximum: float
) -> None:
    values = [float(item) for item in breaks]
    if any(left >= right for left, right in pairwise(values)):
        raise ValueError("Los cortes manuales deben ser estrictamente crecientes.")
    for value in values:
        if not minimum <= value <= maximum:
            raise ValueError(
                "Los cortes manuales deben estar dentro del rango de valores del campo."
            )


def assign_class(value: float, breaks: list[float]) -> int:
    """Índice de clase con semántica step: v < b1; b_i <= v < b_next; v >= b_last."""
    return bisect_right(breaks, value)


def count_by_breaks(values: list[float], breaks: list[float]) -> list[int]:
    counts = [0] * (len(breaks) + 1)
    for value in values:
        counts[assign_class(value, breaks)] += 1
    return counts


def histogram_counts(
    values: list[float], minimum: float, maximum: float, bins: int = 20
) -> list[int]:
    if bins <= 0:
        return []
    if not values:
        return [0] * bins
    if maximum <= minimum:
        return [len(values)] + [0] * (bins - 1)
    counts = [0] * bins
    span = maximum - minimum
    for value in values:
        index = int((value - minimum) / span * bins)
        if index >= bins:
            index = bins - 1
        if index < 0:
            index = 0
        counts[index] += 1
    return counts


def _solve_dp_layer(
    previous: list[float],
    layer: int,
    n: int,
    cost: Callable[[int, int], float],
) -> tuple[list[float], list[int]]:
    infinity = float("inf")
    current = [infinity] * (n + 1)
    current_opt = [0] * (n + 1)

    def solve(left: int, right: int, opt_left: int, opt_right: int) -> None:
        if left > right:
            return
        middle = (left + right) // 2
        best = infinity
        best_index = opt_left
        upper = min(opt_right, middle - 1)
        for split in range(opt_left, upper + 1):
            candidate = previous[split] + cost(split, middle)
            if candidate < best:
                best = candidate
                best_index = split
        current[middle] = best
        current_opt[middle] = best_index
        solve(left, middle - 1, opt_left, best_index)
        solve(middle + 1, right, best_index, opt_right)

    solve(layer, n, layer - 1, n - 1)
    return current, current_opt


def _jenks_dp_breaks(sorted_values: list[float], classes: int) -> list[float]:
    """Fisher-Jenks (k-means 1D) con optimización divide-and-conquer O(k n log n)."""
    data = sorted_values
    n = len(data)
    if n == 0 or classes <= 1:
        return []
    k = min(classes, n)
    prefix_sum = [0.0] * (n + 1)
    prefix_sq = [0.0] * (n + 1)
    for index, value in enumerate(data):
        prefix_sum[index + 1] = prefix_sum[index] + value
        prefix_sq[index + 1] = prefix_sq[index] + value * value

    def cost(start: int, end: int) -> float:
        length = end - start
        total = prefix_sum[end] - prefix_sum[start]
        sq = prefix_sq[end] - prefix_sq[start]
        return max(0.0, sq - total * total / length)

    infinity = float("inf")
    previous = [infinity] * (n + 1)
    for j in range(1, n + 1):
        previous[j] = cost(0, j)
    previous[0] = 0.0
    opt_layers: dict[int, list[int]] = {}

    for layer in range(2, k + 1):
        previous, current_opt = _solve_dp_layer(previous, layer, n, cost)
        opt_layers[layer] = current_opt

    splits: list[int] = []
    position = n
    for layer in range(k, 1, -1):
        split = opt_layers[layer][position]
        splits.append(split)
        position = split
    splits.reverse()
    return [data[split] for split in splits]


def jenks_breaks(values: list[float], classes: int) -> list[float]:
    clean = sorted(float(item) for item in values if math.isfinite(float(item)))
    if len(clean) < 2 or classes < 2:
        return []
    raw = _jenks_dp_breaks(clean, classes)
    return interior_breaks(raw, clean[0], clean[-1])
