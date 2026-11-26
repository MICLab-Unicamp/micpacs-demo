"""
================================================================
MICPACS Logging Configuration for scripts and Orthanc Plugins
================================================================
"""

import os
import sys
import logging
from logging.handlers import RotatingFileHandler
from datetime import datetime, timezone
from pathlib import Path


LOG_FORMAT = "%(asctime)s | %(module)s | %(levelname)s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def build_output_filename(log_dir: str, log_basename: str, file_type: str = "log") -> str:
    """
    Build a timestamped filename for logs or output files.
    Args:
        log_dir: Directory where the file will be stored.
        log_basename: Base name for the file (e.g., "forward", "upload-failed", "query-results").
        file_type: File extension/type (e.g., "log", "jsonl", "txt").
    Returns:
        Absolute path to the generated file.
    """
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return os.path.abspath(f"{log_dir}/{log_basename}-{timestamp}-pid{os.getpid()}.{file_type}")


def setup_logging(log_dir: str, logger_name: str, verbose: bool = False) -> str:
    """
    Configure shared console and optional file logging for CLI scripts.
    Args:
        log_dir: Directory where the log files will be stored.
        logger_name: Name of the logger (e.g., "forward", "upload").
        verbose: If True, set log level to DEBUG; otherwise, INFO.
    Returns:
        Path to the created log file.
    """
    level = logging.DEBUG if verbose else logging.INFO
    handlers = [logging.StreamHandler(sys.stdout)]

    log_path_name = build_output_filename(log_dir=log_dir, log_basename=logger_name, file_type="log")
    log_path = Path(log_path_name)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    handlers.append(
        RotatingFileHandler(
            log_path,
            maxBytes=5*1024*1024,   # 5 MB
            backupCount=100,        # Keep up to 100 old log files
            encoding="utf-8",
        )
    )
    # Set up the root logger with the specified handlers and level
    # Use force=True to override any existing configuration
    logging.basicConfig(
        level=level,
        format=LOG_FORMAT,
        datefmt=DATE_FORMAT,
        handlers=handlers,
        force=True,
    )
    # Show that the logging started
    logging.info("Logging initialized. Verbose mode: %s, Log file: %s", verbose, log_path_name)
    return log_path_name


def setup_events_logging(log_dir: str, logger_name: str) -> str:
    """
    Configure a dedicated rotating logger for specific events.
    Args:
        log_dir: Directory where the log files will be stored.
        logger_name: Name of the logger (e.g., "upload-failed", "forward-failed").
    Returns:
        Path to the created log file.
    """
    log_path_name = build_output_filename(log_dir=log_dir, log_basename=logger_name, file_type="jsonl")
    level = logging.INFO
    handlers = []

    log_path = Path(log_path_name)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        log_path,
        maxBytes=5*1024*1024,   # 5 MB
        backupCount=100,        # Keep up to 100 old log files
        encoding="utf-8",
    )
    # Use message-only formatter for JSONL
    handler.setFormatter(logging.Formatter("%(message)s"))
    handlers.append(handler)
    
    logger = logging.getLogger(logger_name)
    logger.setLevel(level)
    logger.handlers = handlers
    logger.propagate = False
    return log_path_name


def setup_orthanc_plugins_logging(verbose: bool = False) -> None:
    """
    Initialize logging for Orthanc Python plugins (listeners).
    
    This is a simpler version of setup_logging() without file output,
    suitable for Orthanc plugins where file logging is not needed.
    
    In Docker, stderr output appears in `docker logs` alongside other Orthanc logs.
    """
    level = logging.DEBUG if verbose else logging.INFO

    logger = logging.getLogger()

    # Only add handler if not already configured
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT))
        logger.addHandler(handler)

    logger.setLevel(level)
    logging.info("Orthanc plugin logging initialized. Verbose mode: %s", verbose)