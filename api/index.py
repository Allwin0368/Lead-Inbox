"""Vercel Python serverless entrypoint."""

from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from lead_inbox import create_app  # noqa: E402

app = create_app()
