"""The routes of the web application, one module per area."""
from . import assistant, auth, browse, codes, files, items, photos, settings, shopping, templates

ROUTERS = [auth.router, files.router, browse.router, items.router, templates.router, settings.router, photos.router, codes.router, assistant.router, shopping.router]
