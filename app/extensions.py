"""Flask extension instances initialized via the application factory."""

from flask_wtf.csrf import CSRFProtect

from app.db.mongo import MongoManager

mongo = MongoManager()
csrf = CSRFProtect()
