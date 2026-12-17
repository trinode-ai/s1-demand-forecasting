"""WSGI entrypoint for Gunicorn / Render deployment."""

from app.server import app

if __name__ == "__main__":
    app.run()
