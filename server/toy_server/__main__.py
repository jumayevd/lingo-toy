import logging

import uvicorn

from .config import get_settings


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    s = get_settings()
    uvicorn.run("toy_server.main:app", host=s.host, port=s.port, ws_ping_interval=20, ws_ping_timeout=20)


if __name__ == "__main__":
    main()
