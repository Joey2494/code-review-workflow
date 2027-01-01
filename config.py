"""Workflow settings reuse Homework 1 parsing."""
from pathlib import Path
from review_core.config import Settings

def load_settings():
    return Settings.from_env(env_path=Path(__file__).with_name('.env'))
