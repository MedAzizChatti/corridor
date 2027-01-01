"""One JSON object per log line. Inside a run, every line carries its run_id (ADR 0024)."""

import logging

import structlog


def configure_logging() -> None:
    """Only for our own code: uvicorn keeps its format."""
    always: list[structlog.typing.Processor] = [
        structlog.contextvars.merge_contextvars,  # adds run_id
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
    ]
    structlog.configure(
        processors=[*always, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
    )
    handler = logging.StreamHandler()
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=always,  # for the modules that use plain `logging`
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                structlog.processors.format_exc_info,
                structlog.processors.JSONRenderer(),
            ],
        )
    )
    ours = logging.getLogger("app")
    ours.handlers = [handler]
    ours.setLevel(logging.INFO)
    ours.propagate = False
