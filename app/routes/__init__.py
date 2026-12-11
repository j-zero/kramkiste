"""The routes of the web application, one module per area."""
from . import api, assistant, auth, bom, browse, codes, facts, files, items, photos, settings, shopping, templates

ROUTERS = [auth.router, files.router, browse.router, items.router, templates.router, settings.router, photos.router, codes.router, assistant.router, shopping.router, facts.router, bom.router, api.router]
