from __future__ import annotations

import pytest

from nexo.explorer.domain import classification, palettes


def test_equal_breaks_and_assignment() -> None:
    breaks = classification.equal_breaks(0.0, 100.0, 5)
    assert breaks == [20.0, 40.0, 60.0, 80.0]
    assert classification.assign_class(19.9, breaks) == 0
    assert classification.assign_class(20.0, breaks) == 1
    assert classification.assign_class(40.0, breaks) == 2
    assert classification.assign_class(100.0, breaks) == 4
    assert classification.count_by_breaks([20.0, 39.0, 80.0, 99.0], breaks) == [0, 2, 0, 0, 2]


def test_equal_breaks_degenerate_range() -> None:
    assert classification.equal_breaks(5.0, 5.0, 5) == []


def test_quantile_breaks_dedupe_and_interior() -> None:
    assert classification.quantile_breaks([10.0, 20.0, 20.0, 40.0], 0.0, 100.0) == [
        10.0,
        20.0,
        40.0,
    ]
    # los cortes fuera del rango o en los extremos se descartan
    assert classification.quantile_breaks([0.0, 50.0, 100.0], 0.0, 100.0) == [50.0]


def test_stddev_breaks() -> None:
    breaks = classification.stddev_breaks(0.0, 10.0, 5.0, 2.0, 5)
    assert breaks == pytest.approx([2.0, 4.0, 6.0, 8.0])
    assert classification.stddev_breaks(0.0, 10.0, 5.0, 0.0, 5) == []


def test_manual_breaks_validation() -> None:
    classification.validate_manual_breaks((10.0, 20.0), 0.0, 30.0)
    with pytest.raises(ValueError):
        classification.validate_manual_breaks((-1.0, 20.0), 0.0, 30.0)
    with pytest.raises(ValueError):
        classification.validate_manual_breaks((20.0, 10.0), 0.0, 30.0)


def test_jenks_two_clusters() -> None:
    values = [1.0, 2.0, 3.0, 10.0, 11.0, 12.0]
    assert classification.jenks_breaks(values, 2) == [10.0]
    breaks = classification.jenks_breaks(values, 3)
    assert len(breaks) == 2
    assert breaks == sorted(breaks)
    assert all(1.0 < item < 12.0 for item in breaks)


def test_jenks_handles_duplicates_and_small_inputs() -> None:
    assert classification.jenks_breaks([5.0, 5.0, 5.0], 3) == []
    assert classification.jenks_breaks([], 3) == []
    assert classification.jenks_breaks([1.0], 3) == []


def test_histogram_counts() -> None:
    assert classification.histogram_counts([], 0.0, 10.0, 2) == [0, 0]
    assert classification.histogram_counts([5.0, 5.0], 5.0, 5.0, 3) == [2, 0, 0]
    assert classification.histogram_counts([0.0, 4.0, 5.0, 9.0, 10.0], 0.0, 10.0, 2) == [
        2,
        3,
    ]


def test_palettes_sampling_and_interpolation() -> None:
    sequential = palettes.get_palette("seq:blues")
    assert sequential is not None
    colors = palettes.sample_colors(sequential, 5)
    assert len(colors) == 5
    assert all(color.startswith("#") and len(color) == 7 for color in colors)
    assert colors[0] != colors[-1]
    categorical = palettes.get_palette("cat:default")
    assert categorical is not None
    picked = palettes.sample_colors(categorical, 12)
    assert len(picked) == 12
    assert picked[0] == picked[10]
    assert palettes.get_palette("seq:inexistente") is None
    assert palettes.sample_colors(sequential, 5, invert=True) == list(
        reversed(colors)
    )
    normal_stops = palettes.palette_stops(sequential)
    inverted_stops = palettes.palette_stops(sequential, invert=True)
    assert inverted_stops[0]["offset"] == 0.0
    assert inverted_stops[-1]["offset"] == 1.0
    assert inverted_stops[0]["color"] == normal_stops[-1]["color"]
    assert inverted_stops[-1]["color"] == normal_stops[0]["color"]
