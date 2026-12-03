"""Show Associations: draws a connector line on the map between each
association's two features (connectivity, containment, attachment),
color-coded by type - the other half of section 9's visualization work.
Coincident connectivity needs no row, so every connectivity row here is
already between two features that don't touch; containment/attachment can
be coincident or not, and get a connector line either way, same as ArcGIS
Utility Network's own associations layer.
"""

from qgis.core import QgsGeometry, QgsWkbTypes
from qgis.gui import QgsRubberBand
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor

COLORS = {
    "connectivity": QColor(0, 120, 255),
    "containment": QColor(0, 170, 80),
    "attachment": QColor(230, 140, 0),
}
DEFAULT_COLOR = QColor(120, 120, 120)


def _representative_point(layer, fid):
    feature = layer.getFeature(fid)
    if not feature.isValid() or not feature.hasGeometry():
        return None
    return feature.geometry().centroid().asPoint()


class AssociationsOverlay:
    """Owns a set of ``QgsRubberBand``s on ``canvas``, one per association
    row whose both ends resolve to a real feature with geometry. Call
    :meth:`show` once built, :meth:`stop` to take them off the map again
    (also needed on plugin unload, same as any other canvas overlay)."""

    def __init__(self, canvas, layers_by_table: dict, associations_layer):
        self.canvas = canvas
        self.layers_by_table = layers_by_table
        self.associations_layer = associations_layer
        self._bands = []
        self._slots = []

    def show(self):
        self._listen()
        self._rebuild()

    def _listen(self):
        if self._slots:
            return
        layer = self.associations_layer
        self._slots = (
            (layer.featureAdded, lambda _fid: self._rebuild()),
            (layer.featureDeleted, lambda _fid: self._rebuild()),
            (layer.committedFeaturesAdded, lambda _layer_id, _features: self._rebuild()),
            (layer.committedFeaturesRemoved, lambda _layer_id, _ids: self._rebuild()),
        )
        for signal, slot in self._slots:
            signal.connect(slot)

    def _rebuild(self):
        self.clear()
        for feature in self.associations_layer.getFeatures():
            band = self._band_for(feature)
            if band is not None:
                self._bands.append(band)

    def _band_for(self, feature):
        from_layer = self.layers_by_table.get(feature["from_table"])
        to_layer = self.layers_by_table.get(feature["to_table"])
        if from_layer is None or to_layer is None:
            return None
        from_point = _representative_point(from_layer, feature["from_fid"])
        to_point = _representative_point(to_layer, feature["to_fid"])
        if from_point is None or to_point is None:
            return None
        band = QgsRubberBand(self.canvas, QgsWkbTypes.GeometryType.LineGeometry)
        band.setToGeometry(QgsGeometry.fromPolylineXY([from_point, to_point]), None)
        band.setColor(COLORS.get(feature["association_type"], DEFAULT_COLOR))
        band.setWidth(2)
        band.setLineStyle(Qt.PenStyle.DashLine)
        return band

    def clear(self):
        for band in self._bands:
            band.reset()
        self._bands = []

    def stop(self):
        for signal, slot in self._slots:
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        self._slots = []
        self.clear()
