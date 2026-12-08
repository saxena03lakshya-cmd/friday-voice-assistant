"""Configuration loader and logging setup for FRIDAY (mini-jarvis package)."""

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import tomllib
from typing import Any

# Default project paths
PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = PROJECT_ROOT / "config.toml"
MODELS_DIR = PROJECT_ROOT / "models"
LOGS_DIR = PROJECT_ROOT / "logs"

_cached_config: dict[str, Any] | None = None
_loggers: dict[str, logging.Logger] = {}


def get_logger(name: str = "jarvis") -> logging.Logger:
    """Get or create a rotating file logger for FRIDAY."""
    if name in _loggers:
        return _loggers[name]

    logger = logging.getLogger(name)
    logger.setLevel(logging.DEBUG)

    if not logger.handlers:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        log_file = LOGS_DIR / "jarvis.log"

        # Rotate at 1 MB, keep 2 files (Rule 8)
        file_handler = RotatingFileHandler(
            log_file, maxBytes=1_000_000, backupCount=2, encoding="utf-8"
        )
        file_handler.setLevel(logging.DEBUG)
        file_formatter = logging.Formatter(
            "%(asctime)s [%(levelname)s] [%(name)s] %(message)s"
        )
        file_handler.setFormatter(file_formatter)
        logger.addHandler(file_handler)

    _loggers[name] = logger
    return logger


def load_config(path: Path | str | None = None) -> dict[str, Any]:
    """Load configuration from config.toml, returning a dictionary."""
    global _cached_config
    cfg_file = Path(path) if path else CONFIG_PATH

    defaults: dict[str, Any] = {
        "user": {"name": "sir", "city": "Delhi", "country_code": "+91"},
        "llm": {
            "model": "qwen2.5-coder:7b",
            "fallback_model": "llama3.2:3b",
            "url": "http://localhost:11434",
            "keep_alive": "60m",
        },
        "voice": {
            "engine": "kokoro",
            "kokoro_voice": "af_heart",
            "kokoro_lang": "en-us",
            "speed": 0.95,
            "say_voice": "Daniel",
        },
        "wake": {
            "engine": "transcript",
            "words": ["friday", "hey friday", "ok friday"],
        },
        "stt": {
            "model": "models/ggml-small.en-q5_1.bin",
            "tiny_model": "models/ggml-tiny.en-q5_1.bin",
            "threads": 6,
        },
        "listen": {
            "silence_seconds": 0.8,
            "max_seconds": 12,
            "followup_seconds": 5,
        },
        "news": {"rss": "https://feeds.bbci.co.uk/news/rss.xml"},
        "messaging": {"confirm_before_send": True, "test_contact": ""},
    }

    if cfg_file.exists():
        with open(cfg_file, "rb") as f:
            user_cfg = tomllib.load(f)
            for section, values in user_cfg.items():
                if section in defaults and isinstance(values, dict):
                    defaults[section].update(values)
                else:
                    defaults[section] = values

    _cached_config = defaults
    return _cached_config


def get_config() -> dict[str, Any]:
    """Get the cached configuration, loading it if necessary."""
    if _cached_config is None:
        return load_config()
    return _cached_config


if __name__ == "__main__":
    cfg = load_config()
    log = get_logger("config_test")
    log.info("Testing logger and config")
    print("Self-test config.py: successfully loaded configuration:")
    for section, values in cfg.items():
        print(f"  [{section}]: {values}")
