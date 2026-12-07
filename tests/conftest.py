"""Load test settings such as TEST_DATABASE_URL from config/.env.local.

This runs before any test module is imported, so module-level skip checks
already see the values. Variables set in the shell still win.
"""

import os
from pathlib import Path

from dotenv import dotenv_values

root = Path(__file__).resolve().parents[1]
local_env = root / "config" / ".env.local"
if not local_env.is_file():
    local_env = root / ".env.local"
for key, value in dotenv_values(local_env, interpolate=False).items():
    if value and (key.startswith("TEST_") or "_TEST_" in key):
        os.environ.setdefault(key, value)
