"""Keep server logs from recording who took food from a sharing spot.

Uvicorn's access log writes "IP - POST /api/fridges/<id>/items/<item>/gone",
which would link a person (by address) to a specific item they took. For
sharing-spot item routes the address and the ids are dropped from the log.
"""
import logging
import re

_ITEM_PATH = re.compile(r"^/api/fridges/[^/]+/items(/.*)?$")


def _redact(path: str) -> str:
    return re.sub(r"^/api/fridges/[^/]+/items(?:/[^/?]+)?", "/api/fridges/*/items/*", path)


class SharingSpotLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            path = args[2]
            if _ITEM_PATH.match(path.split("?")[0]):
                record.args = ("-", args[1], _redact(path.split("?")[0])) + tuple(args[3:])
        return True


def install() -> None:
    logging.getLogger("uvicorn.access").addFilter(SharingSpotLogFilter())
