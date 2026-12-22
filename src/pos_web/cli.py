"""`restaurant-pos-web`: prepare demo data if needed, then serve the web chat."""

import argparse
import logging
import sys

import uvicorn

from pos_mcp import api
from pos_web.app import STATIC, create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the restaurant web chat.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()

    logging.getLogger("httpx").setLevel(logging.WARNING)
    if not api.POS_API_URL:
        api.prepare_embedded()
    if not (STATIC / "index.html").exists():
        print(
            "The web page is not built: run `npm ci` and `npm run build` in web/. "
            "Serving the API only.",
            file=sys.stderr,
        )
    uvicorn.run(create_app(), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
