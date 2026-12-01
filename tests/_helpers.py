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
        # A widget dropped via deleteLater() (Qt's own dock/dialog teardown
        # paths sometimes do this internally) isn't destroyed until the
        # event loop runs once - without this, its layer references (and so
        # the GeoPackage's file handle) can outlive gc.collect().
        from qgis.PyQt.QtCore import QCoreApplication
        QCoreApplication.processEvents()
        gc.collect()
        if not os.path.exists(path):
            return
        try:
            os.remove(path)
        except PermissionError:
            # A handle is still held somewhere in the widget/signal graph
            # that this test's own objects don't explain (seen with a
            # QDialog never shown or closed, on Windows) - the test's own
            # assertions already ran by this point, so this is a leftover
            # temp file, not a test failure; it's removed at the start of
            # this test's next run instead.
            pass
    test.addCleanup(_release_and_remove)
