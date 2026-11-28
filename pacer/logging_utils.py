import logging
import os
import re


PHONE_RE = re.compile(r"(?<!\d)\d{10}(?!\d)")
INR_AMOUNT_RE = re.compile(r"(?i)\bINR\s*[\d,]+(?:\.\d+)?")


def _redact(message: str) -> str:
    message = PHONE_RE.sub("[REDACTED]", message)
    return INR_AMOUNT_RE.sub("INR [REDACTED]", message)


class PiiRedactionFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = _redact(record.getMessage())
        record.args = ()
        return True


class PiiRedactingFormatter(logging.Formatter):
    def formatException(self, exc_info) -> str:
        return _redact(super().formatException(exc_info))


def setup_logging(path: str = "logs/pacer.log") -> logging.Logger:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    logger = logging.getLogger("pacer")
    logger.handlers.clear()
    logger.setLevel(logging.INFO)
    fh = logging.FileHandler(path, mode="w")
    fh.addFilter(PiiRedactionFilter())
    fh.setFormatter(PiiRedactingFormatter("%(levelname)s %(name)s %(message)s"))
    logger.addHandler(fh)
    logger.propagate = False
    return logger
