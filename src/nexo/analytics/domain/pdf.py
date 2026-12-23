from __future__ import annotations

import textwrap
from datetime import UTC, datetime
from typing import Any

PAGE_WIDTH = 612
PAGE_HEIGHT = 792
MARGIN = 50
LINE_HEIGHT = 14


def _escape(value: Any) -> str:
    text = str(value)
    text = (
        text.replace("\\", "\\\\")
        .replace("(", "\\(")
        .replace(")", "\\)")
        .replace("\r", " ")
        .replace("\n", " ")
    )
    return text.encode("latin-1", "replace").decode("latin-1")


def _text(commands: list[str], x: float, y: float, value: Any, size: int = 10) -> None:
    commands.append(f"BT /F1 {size} Tf {x:.1f} {y:.1f} Td ({_escape(value)}) Tj ET")


def _rect(
    commands: list[str],
    x: float,
    y: float,
    width: float,
    height: float,
    color: tuple[float, float, float],
) -> None:
    commands.append(
        f"{color[0]:.3f} {color[1]:.3f} {color[2]:.3f} rg "
        f"{x:.1f} {y:.1f} {width:.1f} {height:.1f} re f"
    )


def _wrap(value: Any, width: int = 92) -> list[str]:
    text = _escape(value)
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if len(candidate) <= width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word[:width]
    if current:
        lines.append(current)
    return lines or [""]


class _Page:
    def __init__(self) -> None:
        self.commands: list[str] = []
        self.y = PAGE_HEIGHT - MARGIN


def _new_page(title: str, subtitle: str) -> _Page:
    page = _Page()
    _text(page.commands, MARGIN, page.y, title, 18)
    page.y -= 18
    _text(page.commands, MARGIN, page.y, subtitle, 9)
    page.y -= 22
    return page


def render_dashboard_pdf(
    *,
    title: str,
    widgets: list[dict[str, Any]],
    filters: list[str] | None = None,
    generated_at: datetime | None = None,
) -> bytes:
    timestamp = generated_at or datetime.now(UTC)
    subtitle = timestamp.astimezone(UTC).strftime("Generado %Y-%m-%d %H:%M UTC")
    if filters:
        subtitle += f" · filtros: {', '.join(filters)}"
    pages: list[_Page] = []
    page = _new_page(title, subtitle)
    pages.append(page)

    def ensure(space: int) -> None:
        nonlocal page
        if page.y - space < MARGIN + 20:
            page = _new_page(f"{title} (continuación)", subtitle)
            pages.append(page)

    for widget in widgets:
        ensure(56)
        _rect(page.commands, MARGIN, page.y - 25, PAGE_WIDTH - 2 * MARGIN, 30, (0.94, 0.96, 0.95))
        _text(page.commands, MARGIN + 8, page.y - 8, str(widget.get("title") or "Widget"), 12)
        page.y -= 38
        kind = str(widget.get("type") or "")
        if kind == "map":
            _map_summary(page, ensure, widget)
        elif kind == "kpi":
            value = widget.get("value")
            _text(page.commands, MARGIN + 8, page.y, value if value is not None else "—", 22)
            page.y -= 28
        elif kind == "table":
            columns = [str(column) for column in widget.get("columns") or []]
            if columns:
                ensure(18)
                _text(page.commands, MARGIN, page.y, " · ".join(columns), 9)
                page.y -= LINE_HEIGHT
            for row in (widget.get("rows") or [])[:20]:
                ensure(16)
                values = [str(row.get(column, "")) for column in columns]
                _text(page.commands, MARGIN, page.y, " | ".join(values)[:110], 9)
                page.y -= LINE_HEIGHT
        else:
            data = widget.get("data") or []
            maximum = max((abs(float(item.get("value") or 0)) for item in data), default=1) or 1
            for item in data[:18]:
                ensure(18)
                label = str(item.get("label") or "")[:35]
                value = item.get("value")
                _text(page.commands, MARGIN, page.y, label, 9)
                bar_width = min(300.0, 300.0 * abs(float(value or 0)) / maximum)
                _rect(
                    page.commands,
                    MARGIN + 190,
                    page.y - 2,
                    bar_width,
                    9,
                    (0.12, 0.54, 0.44),
                )
                _text(page.commands, MARGIN + 500, page.y, value if value is not None else "", 9)
                page.y -= LINE_HEIGHT
            if not data:
                _text(page.commands, MARGIN, page.y, "Sin datos.", 9)
                page.y -= LINE_HEIGHT
        page.y -= 10

    _text(page.commands, MARGIN, MARGIN - 20, "NEXO — tablero analítico", 8)
    return _pdf_bytes(pages)


def _map_summary(page: _Page, ensure: Any, widget: dict[str, Any]) -> None:
    map_data = widget.get("map") or {}
    analysis = map_data.get("analysis") or {}
    dataset = map_data.get("dataset") or {}
    _text(
        page.commands,
        MARGIN + 8,
        page.y,
        f"Mapa temático: {dataset.get('name') or 'Dataset'} v{dataset.get('version') or ''}",
        10,
    )
    page.y -= LINE_HEIGHT
    description = str(widget.get("description") or "").strip()
    if description:
        for line in textwrap.wrap(description, width=105)[:8]:
            ensure(14)
            _text(page.commands, MARGIN + 8, page.y, line, 8)
            page.y -= 11
    field_label = (analysis.get("fields") or [{}])[0].get("label")
    if field_label:
        _text(page.commands, MARGIN + 8, page.y, f"Campo: {field_label}", 9)
        page.y -= 12
    classification = analysis.get("classification") or {}
    kind = str(classification.get("type") or "")
    entries: list[str] = []
    if kind == "stepped":
        stats = analysis.get("stats") or {}
        for item in classification.get("classes") or []:
            lower = item.get("lower")
            upper = item.get("upper")
            if lower is None and upper is None:
                minimum = stats.get("min")
                maximum = stats.get("max")
                label = (
                    str(minimum)
                    if minimum == maximum
                    else f"{minimum} - {maximum}"
                )
            elif lower is None:
                label = f"< {upper}"
            elif upper is None:
                label = f">= {lower}"
            else:
                label = f"{lower} - {upper}"
            entries.append(f"{label} ({item.get('count', 0)})")
    elif kind == "categorical":
        entries = [
            f"{item.get('label')} ({item.get('count', 0)})"
            for item in classification.get("categories") or []
        ]
    elif kind == "bivariate":
        entries = [
            f"X{int(item.get('ix', 0)) + 1} Y{int(item.get('iy', 0)) + 1} "
            f"({item.get('count', 0)})"
            for item in classification.get("matrix") or []
        ]
    elif kind in {"continuous", "proportional"}:
        entries = [f"{classification.get('min')} - {classification.get('max')}"]
    elif kind == "heatmap":
        entries = ["Densidad relativa"]
    for entry in entries[:10]:
        ensure(14)
        _text(page.commands, MARGIN + 8, page.y, entry, 8)
        page.y -= 12
    no_data = analysis.get("no_data") or {}
    ensure(16)
    _text(
        page.commands,
        MARGIN + 8,
        page.y,
        f"Sin dato: {no_data.get('count', 0)} · vista interactiva y PNG/PDF en la web.",
        8,
    )
    page.y -= LINE_HEIGHT


def _pdf_bytes(pages: list[_Page]) -> bytes:
    objects: list[bytes] = [b""]
    page_ids = [4 + index * 2 for index in range(len(pages))]
    kids = " ".join(f"{page_id} 0 R" for page_id in page_ids)
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for index, page in enumerate(pages):
        content_id = 5 + index * 2
        objects.append(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_WIDTH} {PAGE_HEIGHT}] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>"
            ).encode()
        )
        stream = "\n".join(page.commands).encode("latin-1", "replace")
        objects.append(
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
        )
    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects[1:], start=1):
        offsets.append(len(output))
        output.extend(f"{number} 0 obj\n".encode())
        output.extend(body)
        output.extend(b"\nendobj\n")
    xref = len(output)
    output.extend(f"xref\n0 {len(objects)}\n".encode())
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    output.extend(
        (f"trailer\n<< /Size {len(objects)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n").encode()
    )
    return bytes(output)
