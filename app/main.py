"""Entry point. Run from the app folder:

    uvicorn main:app --reload

The database file defaults to bcfsa_prototype.db in the working directory.
Set BCFSA_DB to choose another path, and BCFSA_SECRET to fix the session key.
"""
import os

from portal.web import create_app

app = create_app(os.environ.get("BCFSA_DB", "bcfsa_prototype.db"))
