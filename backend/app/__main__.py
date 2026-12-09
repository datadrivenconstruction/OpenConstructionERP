# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Entry point for PyInstaller / standalone execution.

Usage:
    python -m app                    # Dev mode
    openconstructionerp-server.exe   # Production (PyInstaller bundle)
"""

import multiprocessing
import os
import sys


def main() -> None:
    """Start the OpenConstructionERP backend server."""
    import uvicorn

    # Parse CLI args: --host X --port Y
    host = "127.0.0.1"
    port = 8741
    args = sys.argv[1:]
    for i, arg in enumerate(args):
        if arg == "--host" and i + 1 < len(args):
            host = args[i + 1]
        elif arg == "--port" and i + 1 < len(args):
            try:
                port = int(args[i + 1])
            except ValueError:
                pass

    # Also check env vars as fallback
    host = os.environ.get("HOST", host)
    port = int(os.environ.get("PORT", str(port)))
    # A served install opens its port at once and finishes startup behind it.
    os.environ.setdefault("OE_BOOT_BACKGROUND", "1")

    # Desktop app mode: serve frontend, production settings
    if getattr(sys, "frozen", False):
        os.environ.setdefault("SERVE_FRONTEND", "1")
        os.environ.setdefault("APP_ENV", "production")
        os.environ.setdefault("APP_DEBUG", "false")

    print(f"Starting OpenConstructionERP on http://{host}:{port}")

    # Use direct app import for PyInstaller compatibility
    from app.core.server_loop import uvicorn_loop_option
    from app.main import create_app

    app = create_app()

    uvicorn.run(
        app,
        host=host,
        port=port,
        log_level="info",
        # Proactor loop that survives a reset client on Windows, see app/core/server_loop.py.
        loop=uvicorn_loop_option(),
        # See app/cli.py: the 5 s default drops reused connections under load.
        timeout_keep_alive=75,
        # Open SSE/WebSocket connections would otherwise block the shutdown handler forever.
        timeout_graceful_shutdown=5,
    )


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
