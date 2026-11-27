#!/usr/bin/env python3
"""Genera un GeoJSON sintético para pruebas de ingesta y teselas."""

from __future__ import annotations

import argparse
import json


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=10_000)
    parser.add_argument("--output", default="/tmp/nexo-ingesta.geojson")
    parser.add_argument("--padding", type=int, default=0, help="Caracteres extra en nombre")
    args = parser.parse_args()
    features = []
    for index in range(1, args.rows + 1):
        x = -74.15 + (index % 1000) * 0.001
        y = 4.55 + (index // 1000) * 0.001
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "codigo": f"GEO-{index:08d}",
                    "nombre": f"Predio sintético {index}" + ("x" * args.padding),
                    "categoria": ["urbano", "rural", "mixto"][index % 3],
                    "valor": index,
                    "documento": f"SINT-{index:08d}",
                },
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [
                        [
                            [x, y],
                            [x + 0.0008, y],
                            [x + 0.0008, y + 0.0008],
                            [x, y + 0.0008],
                            [x, y],
                        ]
                    ],
                },
            }
        )
    with open(args.output, "w", encoding="utf-8") as handle:
        json.dump({"type": "FeatureCollection", "features": features}, handle)
    print(f"GeoJSON: {args.output} ({args.rows:,} features)")


if __name__ == "__main__":
    main()
