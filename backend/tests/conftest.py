"""Keep tests offline: never touch Neon, even though backend/.env has DATABASE_URL.

load_dotenv() does not override variables that are already set, so an empty
DATABASE_URL here makes the app use the in-memory store, checkpointer and store.
The same trick keeps the demo logins from .env out of the tests, and points
the app at the test-only people and policies instead of backend/sample_data.json.
"""

import os
from pathlib import Path

os.environ["DATABASE_URL"] = ""
os.environ["DEMO_PASSWORD"] = ""
os.environ["JWT_SECRET"] = "test-secret-that-is-at-least-32-characters-long"
os.environ["JWT_EXPIRE_MINUTES"] = "480"
os.environ["SAMPLE_DATA_PATH"] = str(Path(__file__).parent / "sample_data.json")
