from pathlib import Path

import email_validator
import uvicorn
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

# The reserved .test identities are enabled only in the isolated preview process.
email_validator.TEST_ENVIRONMENT = True
from app.main import app

website = Path("/repo/website")


@app.get("/web-app/", include_in_schema=False)
@app.get("/web-app/index.html", include_in_schema=False)
def web_app() -> HTMLResponse:
    # Keep browser session cookies on the preview origin.
    page = (website / "web-app/index.html").read_text(encoding="utf-8")
    return HTMLResponse(
        page.replace("<html ", '<html data-core-url="http://127.0.0.1:8010" ', 1)
    )


for directory in ("web-app", "dashboard", "assets", "downloads/assets"):
    app.mount(f"/{directory}", StaticFiles(directory=website / directory, html=True))

uvicorn.run(app, host="0.0.0.0", port=8010)
