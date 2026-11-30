import logging
from threading import Lock


_HANDLER_NAME = "history-rpg-stderr"
_CONFIGURATION_LOCK = Lock()


def configure_logging() -> None:
    logger = logging.getLogger("app")
    with _CONFIGURATION_LOCK:
        if any(handler.name == _HANDLER_NAME for handler in logger.handlers):
            return

        handler = logging.StreamHandler()
        handler.set_name(_HANDLER_NAME)
        handler.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
        logger.setLevel(logging.WARNING)
        logger.propagate = False
        logger.addHandler(handler)
