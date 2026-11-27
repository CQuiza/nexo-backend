#!/usr/bin/env python3
"""Benchmark HTTP de endpoints públicos de NEXO con percentiles p50/p95/p99."""

from __future__ import annotations

import argparse
import asyncio
import time
from dataclasses import dataclass

import httpx

PRD_THRESHOLDS_MS = {
    "catalog": 300.0,
    "detail": 300.0,
    "records": 300.0,
    "dashboard": 300.0,
    "tile": 500.0,
}


@dataclass
class Result:
    name: str
    latencies: list[float]
    errors: int


def percentile(values: list[float], point: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((point / 100) * (len(ordered) - 1))))
    return ordered[index]


async def run_requests(
    name: str,
    client: httpx.AsyncClient,
    url: str,
    *,
    requests: int,
    concurrency: int,
    headers: dict[str, str],
) -> Result:
    semaphore = asyncio.Semaphore(concurrency)
    latencies: list[float] = []
    errors = 0

    async def one() -> None:
        nonlocal errors
        async with semaphore:
            started = time.perf_counter()
            try:
                response = await client.get(url, headers=headers)
                if response.status_code >= 400:
                    errors += 1
            except httpx.HTTPError:
                errors += 1
            finally:
                latencies.append((time.perf_counter() - started) * 1000)

    await asyncio.gather(*(one() for _ in range(requests)))
    return Result(name=name, latencies=latencies, errors=errors)


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--host", default="")
    parser.add_argument("--api-key", default="")
    parser.add_argument("--dataset", default="catastro")
    parser.add_argument("--dashboard", default="municipal")
    parser.add_argument("--requests", type=int, default=60)
    parser.add_argument("--concurrency", type=int, default=10)
    args = parser.parse_args()

    base = args.base_url.rstrip("/")
    headers = {}
    if args.host:
        headers["Host"] = args.host
    if args.api_key:
        headers["X-API-Key"] = args.api_key

    async with httpx.AsyncClient(timeout=60) as client:
        catalog = await client.get(
            f"{base}/api/v1/public/catalog/datasets?limit=100", headers=headers
        )
        catalog.raise_for_status()
        items = catalog.json()["items"]
        dataset = next((item for item in items if item["slug"] == args.dataset), items[0])
        dataset_id = dataset["id"]
        dashboards = await client.get(f"{base}/api/v1/public/analytics/dashboards", headers=headers)
        dashboards.raise_for_status()
        dashboard = next(
            (item for item in dashboards.json() if item["slug"] == args.dashboard),
            dashboards.json()[0],
        )

        targets = [
            ("catalog", f"{base}/api/v1/public/catalog/datasets?limit=12"),
            ("detail", f"{base}/api/v1/public/catalog/{dataset_id}"),
            (
                "dashboard",
                f"{base}/api/v1/public/analytics/dashboards/{dashboard['slug']}",
            ),
        ]
        if args.api_key:
            targets.append(
                (
                    "records",
                    f"{base}/api/v1/public-api/datasets/{dataset['slug']}/records?limit=50",
                )
            )
        results = []
        for name, url in targets:
            result = await run_requests(
                name,
                client,
                url,
                requests=args.requests,
                concurrency=args.concurrency,
                headers=headers,
            )
            results.append(result)

        print(f"Benchmark: {base} · dataset={dataset['slug']} · dashboard={dashboard['slug']}")
        print(f"requests={args.requests} concurrency={args.concurrency}")
        print()
        print(
            f"{'endpoint':<12} {'p50 ms':>9} {'p95 ms':>9} {'p99 ms':>9} {'errors':>7} {'meta':>7}"
        )
        failed = False
        for result in results:
            p50 = percentile(result.latencies, 50)
            p95 = percentile(result.latencies, 95)
            p99 = percentile(result.latencies, 99)
            target = PRD_THRESHOLDS_MS[result.name]
            status = "OK" if p95 <= target and result.errors == 0 else "FALLA"
            print(
                f"{result.name:<12} {p50:9.1f} {p95:9.1f} {p99:9.1f} "
                f"{result.errors:7d} {target:7.0f} {status}"
            )
            if p95 > target or result.errors:
                failed = True
        if failed:
            print("\nResultado: no cumple las metas del PRD en este entorno.")
            return 1
        print("\nResultado: dentro de las metas del PRD.")
        return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
