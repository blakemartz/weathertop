"""python -m weathertop serve [--host H] [--port P] | ui [--host H] [--port P] | openapi

serve    run the API (uvicorn); settings from WEATHERTOP_* (settings.py)
ui       run the UI server (ui.py): the built app from WEATHERTOP_UI_DIR (default /app/ui, where the image has
         it), the API's paths forwarded to WEATHERTOP_UI_API_URL when it's set, and a deployment's own
         /branding/theme.css from WEATHERTOP_UI_BRANDING_DIR when it's set. It links to the source code at
         WEATHERTOP_UI_SOURCE_URL (unset: the public repository; empty: no links)
openapi  print the OpenAPI document as YAML (scripts/run.sh openapi writes api/openapi.yaml)
"""

from __future__ import annotations

import argparse
import logging
import sys


def main() -> None:
    parser = argparse.ArgumentParser(prog="weathertop")
    sub = parser.add_subparsers(dest="cmd", required=True)
    serve = sub.add_parser("serve")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, default=8000)
    ui = sub.add_parser("ui")
    ui.add_argument("--host", default="0.0.0.0")
    ui.add_argument("--port", type=int, default=8000)
    sub.add_parser("openapi")
    args = parser.parse_args()

    if args.cmd == "openapi":
        import yaml

        from .api import create_app
        from .settings import Settings

        spec = create_app(Settings(refresh_on_start=False)).openapi()
        sys.stdout.write(yaml.safe_dump(spec, sort_keys=False, allow_unicode=True, width=120))
        return

    import uvicorn

    if args.cmd == "ui":
        import os

        from .ui import PUBLIC_SOURCE_URL, create_ui_app

        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
        app = create_ui_app(os.environ.get("WEATHERTOP_UI_DIR", "/app/ui"),
                            os.environ.get("WEATHERTOP_UI_API_URL") or None,
                            branding_dir=os.environ.get("WEATHERTOP_UI_BRANDING_DIR") or None,
                            source_url=os.environ.get("WEATHERTOP_UI_SOURCE_URL", PUBLIC_SOURCE_URL).strip())
        uvicorn.run(app, host=args.host, port=args.port, log_level="info", proxy_headers=True,
                    forwarded_allow_ips="*")
        return

    from .api import create_app

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    uvicorn.run(create_app(), host=args.host, port=args.port, log_level="info", proxy_headers=True,
                forwarded_allow_ips="*")


if __name__ == "__main__":
    main()
