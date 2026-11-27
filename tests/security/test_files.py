from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from nexo.ingestion.domain.security import validate_content, validate_upload_request
from nexo.shared.domain.errors import ValidationError


def test_zip_traversal_and_macro_are_rejected(tmp_path: Path) -> None:
    traversal = tmp_path / "evil.zip"
    with zipfile.ZipFile(traversal, "w") as archive:
        archive.writestr("../evil.shp", b"x")
        archive.writestr("../evil.dbf", b"x")
    with pytest.raises(ValidationError):
        validate_content(traversal, "shapefile")

    macro = tmp_path / "macro.xlsx"
    with zipfile.ZipFile(macro, "w") as archive:
        archive.writestr("xl/vbaProject.bin", b"macro")
        archive.writestr("xl/workbook.xml", b"<x/>")
    with pytest.raises(ValidationError):
        validate_content(macro, "xlsx")


def test_upload_limits_and_null_bytes(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        validate_upload_request(
            filename="datos.csv", size_bytes=0, content_type="text/csv", max_bytes=10**9
        )
    bad = tmp_path / "bad.csv"
    bad.write_bytes(b"a,b\n\x00,1\n")
    with pytest.raises(ValidationError):
        validate_content(bad, "csv")
