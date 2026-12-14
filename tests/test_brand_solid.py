import unittest
from unittest.mock import MagicMock, patch
from PySide6.QtCore import QRectF
from brand_background import curve_pixmap, paint_curve, LIGHT_CURVE, DARK_CURVE


class SolidBrandTests(unittest.TestCase):
    def test_solid_interior_uses_exact_theme_colors(self):
        for dark, color in ((False, LIGHT_CURVE), (True, DARK_CURVE)):
            image = curve_pixmap(dark).toImage()
            opaque = 0
            for y in range(0, image.height(), 12):
                for x in range(0, image.width(), 12):
                    pixel = image.pixelColor(x, y)
                    if pixel.alpha() == 255:
                        self.assertEqual(pixel.name().upper(), color)
                        opaque += 1
            self.assertGreater(opaque, 100)
            self.assertEqual(image.pixelColor(0, 0).alpha(), 0)

    def test_no_global_translucency_and_painter_state_restored(self):
        painter = MagicMock()
        with patch('brand_background.is_dark', return_value=False):
            paint_curve(painter, QRectF(0,0,400,132))
        painter.setOpacity.assert_called_once_with(1.0)
        painter.save.assert_called_once()
        painter.restore.assert_called_once()
