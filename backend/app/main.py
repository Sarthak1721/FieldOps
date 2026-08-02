"""ASGI entrypoint.

This module exists for one reason: to give uvicorn an importable application
object, so that `uvicorn app.main:app` works.

It is deliberately three lines. All construction logic lives in app/factory.py.
Importing THIS module builds an application (and therefore reads .env);
importing app.factory does not. Tests import the factory, never this file.
"""

from app.factory import create_app

# uvicorn imports this name: `uvicorn app.main:app`
app = create_app()
