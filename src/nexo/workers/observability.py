from __future__ import annotations

import time

from celery.signals import task_failure, task_postrun, task_prerun

from nexo.bootstrap.metrics import CELERY_DURATION, CELERY_TASKS

_started: dict[str, float] = {}


def register_worker_metrics() -> None:
    @task_prerun.connect(weak=False)
    def _prerun(task_id: str, task: object, **_: object) -> None:
        _started[task_id] = time.monotonic()

    @task_postrun.connect(weak=False)
    def _postrun(task_id: str, task: object, state: str | None = None, **_: object) -> None:
        name = getattr(task, "name", "unknown")
        CELERY_TASKS.labels(name, state or "unknown").inc()
        started = _started.pop(task_id, None)
        if started is not None:
            CELERY_DURATION.labels(name).observe(time.monotonic() - started)

    @task_failure.connect(weak=False)
    def _failure(task_id: str, task: object, **_: object) -> None:
        CELERY_TASKS.labels(getattr(task, "name", "unknown"), "FAILURE").inc()
