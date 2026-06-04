"""Prometheus metrics."""

from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST

REQUEST_COUNT = Counter(
    "contract_generator_requests_total",
    "Total HTTP requests",
    ["method", "endpoint", "status"],
)

GENERATION_COUNT = Counter(
    "contract_generator_generations_total",
    "Total contract generations",
    ["document_type", "status"],
)

INGESTION_COUNT = Counter(
    "contract_generator_ingestions_total",
    "Total document ingestions",
    ["format", "status"],
)

GENERATION_LATENCY = Histogram(
    "contract_generator_generation_seconds",
    "Contract generation latency",
    buckets=(0.5, 1, 2, 5, 10, 30, 60, 120),
)


def metrics_response() -> tuple[bytes, str]:
    return generate_latest(), CONTENT_TYPE_LATEST
