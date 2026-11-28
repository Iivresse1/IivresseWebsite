from pathlib import Path

from fastapi.staticfiles import StaticFiles

from service.controller import app


FRONTEND_DIR=Path(__file__).resolve().parents[4]/"frontend"
app.mount("/",StaticFiles(directory=FRONTEND_DIR,html=True),name="frontend")
