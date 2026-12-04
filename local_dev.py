"""Start the explicitly configured local PDF development runtime."""

from __future__ import annotations

import os
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent
LOCAL_ENV_FILE = PROJECT_ROOT / ".env.local"


def load_local_environment() -> None:
    if not LOCAL_ENV_FILE.is_file():
        raise RuntimeError(
            "Missing .env.local. Copy .env.local.example to .env.local and set its required values."
        )

    for line_number, raw_line in enumerate(
        LOCAL_ENV_FILE.read_text(encoding="utf-8").splitlines(), start=1
    ):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        name, separator, value = line.partition("=")
        if not separator or not name.strip():
            raise RuntimeError(f"Invalid .env.local entry on line {line_number}.")
        key = name.strip()
        clean_value = value.strip()
        if len(clean_value) >= 2 and clean_value[0] == clean_value[-1] and clean_value[0] in "\"'":
            clean_value = clean_value[1:-1]
        os.environ[key] = clean_value

    if os.environ.get("PDF_RUNTIME", "").strip().lower() != "local":
        raise RuntimeError(".env.local must set PDF_RUNTIME=local.")


def main() -> None:
    os.chdir(PROJECT_ROOT)
    load_local_environment()
    from app import create_app

    app = create_app()
    app.run(host="127.0.0.1", port=5000, debug=True, use_reloader=False)


if __name__ == "__main__":
    main()
