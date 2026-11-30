"""Prepare the private unpacked extension without publishing the install token."""

import json
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENV_FILE = ROOT.parent / ".env.x-agent-feed.local"
CONFIG_FILE = ROOT / "src" / "config.local.js"


def main() -> None:
    if ENV_FILE.exists():
        token = next((line.partition("=")[2].strip() for line in ENV_FILE.read_text(encoding="utf-8").splitlines()
                      if line.startswith("X_AGENT_FEED_TOKEN=")), "")
        if len(token) < 32:
            raise SystemExit("Existing private environment file has an invalid token")
    else:
        token = secrets.token_urlsafe(48)
        ENV_FILE.write_text(f"X_AGENT_FEED_TOKEN={token}\n", encoding="utf-8")
        ENV_FILE.chmod(0o600)
    CONFIG_FILE.write_text(f"export const config = {json.dumps({'apiBase': 'https://api.odaily.uk/x-agent-feed', 'token': token})};\n", encoding="utf-8")
    print(f"Ready to load unpacked: {ROOT}")
    print("Private server environment file: .env.x-agent-feed.local")


if __name__ == "__main__":
    main()
