import os

from flask_restful import Resource
from packaging.version import Version as packaging_version

from locutus._version import __version__


class Version(Resource):
    def get(self):
        """Retrieve the VERSION environment variable. The version is set at
        deployment."""

        version = os.getenv("VERSION") or __version__

        v = packaging_version(version)

        return {"version": v.public}
