"""Keep tests offline: never touch Neon, even though backend/.env has DATABASE_URL.

load_dotenv() does not override variables that are already set, so an empty
DATABASE_URL here makes the app use the in-memory store, checkpointer and store.
"""

import os

os.environ["DATABASE_URL"] = ""
