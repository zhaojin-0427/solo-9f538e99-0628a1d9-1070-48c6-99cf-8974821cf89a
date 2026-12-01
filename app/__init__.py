from __future__ import annotations

from flask import Flask

from . import db


def create_app(database_path=None):
    app = Flask(__name__)
    app.config["SECRET_KEY"] = "proof-sheet-local-secret"
    if database_path:
        app.config["PROOF_DB"] = database_path
        db.set_default_path(database_path)

    app.db_path = db.db_path
    db.init_db(db.db_path())

    from . import routes
    app.register_blueprint(routes.bp)
    return app
