# app/core/logging.py
import logging
import os
from logging.handlers import RotatingFileHandler

def configure_logging(level: str, *, log_to_file: bool = False, log_file_path: str = "logs/app.log",
                      max_bytes: int = 10_000_000, backup_count: int = 5) -> None:
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))

    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")

    # Always log to stdout
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    root.handlers = [sh]

    if log_to_file:
        os.makedirs(os.path.dirname(log_file_path), exist_ok=True)
        fh = RotatingFileHandler(log_file_path, maxBytes=max_bytes, backupCount=backup_count)
        fh.setFormatter(fmt)
        root.addHandler(fh)
