from __future__ import annotations

from nexo.records.domain.validation import validate_record
from nexo.shared.domain.geometry import geometry_dimension


def _schema(dimension: str) -> dict:
    return {
        "fields": [
            {
                "name": "geom",
                "label": "Geometría",
                "type": "geo",
                "geo_role": "point",
                "dimension": dimension,
            }
        ]
    }


def test_geometry_dimension_detection() -> None:
    assert geometry_dimension({"type": "Point", "coordinates": [1, 2]}) == 2
    assert geometry_dimension({"type": "Point", "coordinates": [1, 2, 3]}) == 3
    assert (
        geometry_dimension({"type": "LineString", "coordinates": [[1, 2, 3], [4, 5, 6]]}) == 3
    )
    assert (
        geometry_dimension(
            {"type": "Polygon", "coordinates": [[[1, 2, 3], [4, 5, 6], [1, 2, 3]]]}
        )
        == 3
    )


def test_validate_record_rejects_dimension_mismatch() -> None:
    point_2d = {"type": "Point", "coordinates": [1, 2]}
    point_3d = {"type": "Point", "coordinates": [1, 2, 3]}

    _, issues = validate_record(_schema("2d"), {}, geometry=point_2d)
    assert issues == []

    _, issues = validate_record(_schema("3d"), {}, geometry=point_3d)
    assert issues == []

    _, issues = validate_record(_schema("2d"), {}, geometry=point_3d)
    assert [issue.code for issue in issues] == ["geometry_dimension"]

    _, issues = validate_record(_schema("3d"), {}, geometry=point_2d)
    assert [issue.code for issue in issues] == ["geometry_dimension"]
