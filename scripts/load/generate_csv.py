#!/usr/bin/env python3
"""Genera un CSV sintético para pruebas de ingesta."""

from __future__ import annotations

import argparse
import csv


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=100_000)
    parser.add_argument("--output", default="/tmp/nexo-ingesta.csv")
    args = parser.parse_args()
    with open(args.output, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["codigo", "nombre", "categoria", "valor", "fecha", "documento", "correo"])
        for index in range(1, args.rows + 1):
            writer.writerow(
                [
                    f"CSV-{index:08d}",
                    f"Registro sintético {index}",
                    ["urbano", "rural", "mixto"][index % 3],
                    index,
                    f"2025-{1 + index % 12:02d}-10",
                    f"SINT-{index:08d}",
                    f"demo{index}@example.org",
                ]
            )
    print(f"CSV: {args.output} ({args.rows:,} filas)")


if __name__ == "__main__":
    main()
