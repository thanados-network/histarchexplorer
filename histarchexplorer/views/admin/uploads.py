"""Upload serving routes keeping top-level endpoint names."""

from flask import Flask
from werkzeug import Response

from histarchexplorer.services.admin_files import send_uploaded_file


def register_upload_routes(flask_app: Flask) -> None:
    """Register sandboxed /uploads/* endpoints directly on flask_app."""

    @flask_app.route('/uploads/logos/<filename>')
    def uploaded_logo(filename: str) -> Response:
        return send_uploaded_file(flask_app.root_path, 'logos', filename)

    @flask_app.route('/uploads/assets/<filename>')
    def uploaded_asset(filename: str) -> Response:
        return send_uploaded_file(flask_app.root_path, 'assets', filename)

    @flask_app.route('/uploads/team/<filename>')
    def uploaded_team(filename: str) -> Response:
        return send_uploaded_file(flask_app.root_path, 'team', filename)

    @flask_app.route('/uploads/icons/<filename>')
    def uploaded_icon(filename: str) -> Response:
        return send_uploaded_file(flask_app.root_path, 'icons', filename)

    @flask_app.route('/uploads/favicon.ico')
    def uploaded_favicon() -> Response:
        return send_uploaded_file(flask_app.root_path, '', 'favicon.ico')
