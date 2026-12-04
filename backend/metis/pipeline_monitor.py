"""Publish bounded, payload-free pipeline metrics to container logs."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
from collections.abc import Awaitable, Callable

from metis.config import settings

logger = logging.getLogger("metis.pipeline_monitor")


def emit_cloudwatch_metrics(metrics: dict[str, int | float], **dimensions: str) -> None:
    if not settings.cloudwatch_pipeline_scope:
        return
    dimensions = {"Deployment": settings.cloudwatch_pipeline_scope, **dimensions}
    event = {
        "_aws": {
            "Timestamp": time.time_ns() // 1_000_000,
            "CloudWatchMetrics": [{
                "Namespace": "Metis/Pipeline",
                "Dimensions": [list(dimensions)],
                "Metrics": [
                    {"Name": name, "Unit": "Seconds" if name.endswith("Seconds") else "Count"}
                    for name in metrics
                ],
            }],
        },
        **dimensions,
        **metrics,
    }
    # CloudWatch reads the outer JSON document directly from the container log.
    sys.stdout.write(json.dumps(event, separators=(",", ":")) + "\n")
    sys.stdout.flush()


async def monitor_pipeline(sample: Callable[[], Awaitable[None]]) -> None:
    while True:
        try:
            await sample()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Pipeline metrics sample failed (%s)", type(exc).__name__)
        await asyncio.sleep(30)
