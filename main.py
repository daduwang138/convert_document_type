from __future__ import annotations

import threading
import webbrowser

import uvicorn

from convert_tool.config.settings import Settings
from convert_tool.interfaces.http.app import create_app


def main() -> None:
    settings = Settings.from_env()
    app = create_app(settings)
    if settings.open_browser:
        url = f"http://{settings.host}:{settings.port}/"
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    main()
