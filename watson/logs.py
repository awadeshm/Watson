"""Logging to data/logs/watson.log (rotated) and stderr."""
import logging
from logging.handlers import RotatingFileHandler

from watson import config


def setup(level: int = logging.INFO) -> None:
    root = logging.getLogger()
    if any(getattr(h, "_watson", False) for h in root.handlers):
        return
    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fh = RotatingFileHandler(config.LOG_DIR / "watson.log", maxBytes=5_000_000, backupCount=5)
    sh = logging.StreamHandler()
    for h in (fh, sh):
        h.setFormatter(fmt)
        h._watson = True
        root.addHandler(h)
    root.setLevel(level)
