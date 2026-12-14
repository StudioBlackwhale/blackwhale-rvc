from pathlib import Path
import unittest
from PIL import Image
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt
import icon_assets
import theme_manager


class CaptionSizingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def test_caption_dpi_and_both_themes_have_safe_edges(self):
        old=theme_manager.is_dark()
        try:
            for theme in ('light','dark'):
                theme_manager.set_dark(theme == 'dark')
                for ratio in (1,1.25,1.5,1.75,2,3):
                    for canvas in (30,36):
                        pix=icon_assets.caption_pixmap(ratio,canvas)
                        self.assertFalse(pix.isNull())
                        self.assertLessEqual(abs(pix.deviceIndependentSize().width()-canvas),.5)
                        im=pix.toImage()
                        for x,y in [(x,0) for x in range(im.width())]+[(x,im.height()-1) for x in range(im.width())]+[(0,y) for y in range(im.height())]+[(im.width()-1,y) for y in range(im.height())]:
                            self.assertLess(im.pixelColor(x,y).alpha(),16)
        finally:
            theme_manager.set_dark(old)

    def test_native_ico_all_sizes_and_transparent_guard(self):
        for filename in ('app_icon.ico','app_icon_outlined.ico'):
            with Image.open(icon_assets.ROOT/filename) as ico:
                self.assertEqual(ico.ico.sizes(), {(s,s) for s in (16,20,24,32,40,48,64,128,256)})
                for size in ico.ico.sizes():
                    alpha=ico.ico.getimage(size).convert('RGBA').getchannel('A')
                    box=alpha.getbbox()
                    self.assertGreaterEqual(box[0],1)
                    self.assertGreaterEqual(box[1],1)
                    self.assertLessEqual(box[2],size[0]-1)
                    self.assertLessEqual(box[3],size[1]-1)
