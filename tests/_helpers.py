"""Shared test helpers."""

import gc
import os


def cleanup_gpkg(test, path, *attr_names):
    """Register a cleanup that drops ``test``'s references to the layer
    objects named in ``attr_names`` before deleting ``path``.

    A QgsVectorLayer still referenced by the test instance keeps the
    GeoPackage's file handle open; addCleanup callbacks run while that
    instance (and so those attributes) are still alive, so removing the
    file before releasing them fails on Windows with a PermissionError.
    """
    def _release_and_remove():
        for name in attr_names:
            if hasattr(test, name):
                setattr(test, name, None)
        gc.collect()
        if os.path.exists(path):
            os.remove(path)
    test.addCleanup(_release_and_remove)
