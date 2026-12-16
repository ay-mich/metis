"""Keep the shipped server idle timeout clear of periodic OTLP export boundaries."""

import json
from pathlib import Path


def test_container_keeps_connections_across_periodic_otlp_flushes() -> None:
    dockerfile = Path(__file__).resolve().parents[2] / "Dockerfile"
    command = next(line[4:] for line in dockerfile.read_text().splitlines() if line.startswith("CMD "))
    args = json.loads(command)
    assert args[:2] == ["uvicorn", "metis.main:app"]
    timeout = int(args[args.index("--timeout-keep-alive") + 1])
    # A minute of idle time covers multiple skipped batches. Avoid expiring
    # at the same instant as the next five-second flush.
    assert timeout > 60 and timeout % 5 != 0
