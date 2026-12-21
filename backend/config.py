"""Backend paths and legacy LLM configuration."""

import os
from importlib.util import find_spec
from pathlib import Path

from dotenv import load_dotenv

# Project root
ROOT_DIR = Path(__file__).resolve().parent
DATA_DIR = ROOT_DIR / "data"
LOG_DIR = DATA_DIR / "logs"

# Environment file
ENV_FILE_PATH = ROOT_DIR / ".env"
load_dotenv(dotenv_path=ENV_FILE_PATH)

# LiteLLM ships the tiktoken vocabulary files. Locate them without importing
# LiteLLM, which initializes its own clients and changes process settings.
if "TIKTOKEN_CACHE_DIR" not in os.environ and "DATA_GYM_CACHE_DIR" not in os.environ:
    _litellm = find_spec("litellm")
    if _litellm and _litellm.origin:
        os.environ["TIKTOKEN_CACHE_DIR"] = str(
            Path(_litellm.origin).parent / "litellm_core_utils" / "tokenizers"
        )
TIKTOKEN_CACHE_DIR = os.environ.get("TIKTOKEN_CACHE_DIR", os.environ.get("DATA_GYM_CACHE_DIR"))

# LLM configuration (may be adjusted manually when needed)
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "http://localhost:11434/v1")
LLM_MODEL = os.environ.get("LLM_MODEL", "gpt-4o-mini")
LLM_API_KEY = os.environ.get("LLM_API_KEY")
LLM_MAX_TOKENS = 512
