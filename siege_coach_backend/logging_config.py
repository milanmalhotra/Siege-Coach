"""One-time stderr logging setup, called by both entrypoints (agent.py's CLI main() and
server.py's module load) so LOG_LEVEL is honored regardless of which one runs first."""
import logging
import os
import sys

_configured = False


def configure_logging() -> None:
    global _configured
    if _configured:
        return
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
        force=True,
    )
    _configured = True
