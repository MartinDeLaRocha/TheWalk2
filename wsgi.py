"""Vercel WSGI entrypoint for the shared daily virtual walk."""

import os

from daily_app import create_application
from daily_walk import DailyWalkState, VercelBlobStateStore, rest_map_image_url


def create_wsgi_components():
    """Select durable Blob storage on Vercel and file storage for local use."""
    storage = os.environ.get("THEWALK_STORAGE", "auto").strip().lower()
    on_vercel = os.environ.get("VERCEL") == "1"
    image_loader = None if on_vercel else rest_map_image_url
    if storage == "blob" or (storage == "auto" and on_vercel):
        service = DailyWalkState(state_store=VercelBlobStateStore(), map_image_loader=image_loader)
    elif storage in ("auto", "file"):
        service = DailyWalkState(map_image_loader=image_loader)
    else:
        raise RuntimeError("THEWALK_STORAGE must be 'auto', 'file', or 'blob'")
    return service, create_application(service)


state_service, app = create_wsgi_components()
application = app
