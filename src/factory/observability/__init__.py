"""OpenTelemetry setup, metrics, run timeline.

``tracing`` exports the run's spans to Langfuse (decision 0042); ``events`` writes the
``events`` rows of the run timeline.
"""

from factory.observability.tracing import (
    Scrubber,
    Tracing,
    trace_id_hex,
    traced_stage_nodes,
)

__all__ = ["Scrubber", "Tracing", "trace_id_hex", "traced_stage_nodes"]
