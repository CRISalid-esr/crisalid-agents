"""Local development only: chat API without authentication.

Every request runs as a fake "dev" user, whatever token it carries, and no token is sent to the
MCP toolbox (run it with ``tools.yaml``). Never use it in a deployment: it listens on localhost only.
"""

import os
import sys
import time
from pathlib import Path

import uvicorn

PROJECT_ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(PROJECT_ROOT))

# Set before chat_api.main loads .env, which does not override existing variables
os.environ["KEYCLOAK_CLIENT_ID"] = ""
os.environ["AGENT_ALLOW_LIST"] = ""

from chat_api.auth import optional_user, require_user  # noqa: E402
from chat_api.main import app  # noqa: E402
from common.user_context import UserPrincipal  # noqa: E402


def dev_user() -> UserPrincipal:
    return UserPrincipal(
        sub="dev",
        username="dev",
        email=None,
        client_id="dev",
        token="",
        exp=int(time.time()) + 86400,
        jti=None,
    )


app.dependency_overrides[require_user] = dev_user
app.dependency_overrides[optional_user] = dev_user

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("PORT", "9100")))
