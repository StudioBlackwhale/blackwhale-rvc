import os
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtCore import QRectF, QPoint
from PySide6.QtGui import QImage, QColor, QPainter
from PySide6.QtWidgets import QScrollArea
from theme_manager import set_dark
from ui_i18n import SUPPORTED_LANGUAGES, set_language
from brand_background import BrandSurface, BrandScrollArea, curve_pixmap, curve_rect, paint_curve
from program_settings import ProgramSettingsDialog
import test_model_settings as fixtures


class BackgroundTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_dark, False)
        self.addCleanup(set_language, 'ja_JP')
        self.window = self.fixture.window
        self.app = self.fixture.app

    def test_asset_cache_and_geometry(self):
        light, dark = curve_pixmap(False), curve_pixmap(True)
        self.assertFalse(light.isNull())
        self.assertEqual(light.size(), dark.size())
        self.assertIs(curve_pixmap(False), light)
        self.assertIs(curve_pixmap(True), dark)
        self.assertNotEqual(light.toImage(), dark.toImage())
        self.assertTrue(light.hasAlphaChannel())
        for width, height in ((400,132),(680,500),(1020,600)):
            bounds = QRectF(0,0,width,height)
            target = curve_rect(bounds, light.width()/light.height())
            self.assertTrue(bounds.contains(target))
            self.assertEqual(target.center(), bounds.center())
            self.assertAlmostEqual(target.width()/width, .78)

    def test_main_has_no_background_curve(self):
        self.window.show()
        self.app.processEvents()
        surface = self.window.centralWidget()
        self.assertNotIsInstance(surface, BrandSurface)
        for size in ((1020,720),(1280,900),(800,655)):
            self.window.resize(*size)
            self.app.processEvents()
            normal = surface.grab().toImage()
            with patch('brand_background.paint_curve', new=lambda *args: None):
                plain = surface.grab().toImage()
            self.assertEqual(normal, plain)

    def test_mini_has_no_background_curve_with_volume_open_or_closed(self):
        self.window.enter_mini_mode()
        mini = self.window._mini_window
        self.addCleanup(mini.hide)
        self.app.processEvents()
        for dark in (False, True):
            set_dark(dark)
            for expanded in (False, True):
                if expanded:
                    mini.volume_button.click()
                elif mini.volume_button.panel is not None:
                    mini.volume_button.panel.hide()
                self.app.processEvents()
                calls = []
                with patch('brand_background.paint_curve', new=lambda *args: calls.append(True)):
                    mini.grab()
                self.assertEqual(calls, [])
                self.assertFalse(mini.logo.pixmap().isNull())

    def test_theme_and_settings_frame_previews_without_audio_changes(self):
        self.window.on_language_changed(SUPPORTED_LANGUAGES.index('ko_KR'), persist=False)
        self.window.resize(1020,720)
        self.window.show()
        self.app.processEvents()
        self.assertNotIsInstance(self.window.centralWidget(), BrandSurface)
        dialog = ProgramSettingsDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.hide)
        dialog.show()
        self.app.processEvents()
        output = Path(os.environ['TEMP']).parent/'brand-preview'
        output.mkdir(exist_ok=True)
        backend = self.window.backend_controller
        backend.reset_mock()
        for dark in (False,True):
            set_dark(dark)
            self.app.processEvents()
            theme = 'dark' if dark else 'light'
            self.window.grab().save(str(output/('main-'+theme+'.png')))
            self.window.content_wrapper.grab().save(str(output/('main-content-'+theme+'.png')))
            for i in range(dialog.tabs.count()):
                dialog.tabs.setCurrentIndex(i)
                self.app.processEvents()
                page = dialog.tabs.widget(i)
                if isinstance(page,QScrollArea):
                    self.assertIsInstance(page,BrandScrollArea)
                    self.assertNotIsInstance(page.widget(),BrandSurface)
                    self.assertFalse(page.widget().autoFillBackground())
                else:
                    self.assertIsInstance(page,BrandSurface)
                self.assertTrue(dialog.tabs.isAncestorOf(page))
                dialog.grab().save(str(output/('settings-'+str(i)+'-'+theme+'.png')))
        for name in ('start','stop','shutdown','preload','update'):
            getattr(backend,name).assert_not_called()

    def test_shortcut_curve_is_fixed_to_viewport_when_scrolling(self):
        dialog = ProgramSettingsDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.hide)
        scroll = next(dialog.tabs.widget(i) for i in range(dialog.tabs.count())
                      if isinstance(dialog.tabs.widget(i), BrandScrollArea))
        dialog.tabs.setCurrentWidget(scroll)
        dialog.show()
        self.app.processEvents()
        scroll.widget().setMinimumHeight(scroll.viewport().height()+400)
        self.app.processEvents()
        bar = scroll.verticalScrollBar()
        self.assertGreater(bar.maximum(),0)
        output = Path(os.environ['TEMP']).parent/'brand-preview'
        output.mkdir(exist_ok=True)
        for dark in (False,True):
            set_dark(dark)
            self.app.processEvents()
            bounds = []
            origins = []
            for value in (0,bar.maximum()//2,bar.maximum()):
                bar.setValue(value)
                self.app.processEvents()
                origins.append(scroll.widget().y())
                # Keep a copy of the bounds only: a Mock(wraps=...) would hold the
                # QPainter after painting and a later garbage collection would
                # end it on a freed device (see test_mini_mode).
                seen = []

                def record(painter, area, *args, **kwargs):
                    seen.append(QRectF(area))
                    return paint_curve(painter, area, *args, **kwargs)

                with patch('brand_background.paint_curve', record):
                    dialog.grab().save(str(output/('shortcuts-%s-%d.png' % ('dark' if dark else 'light',value))))
                self.assertTrue(seen)
                bounds.append(seen[-1])
            self.assertEqual(bounds,[QRectF(scroll.viewport().rect())]*3)
            self.assertGreater(origins[0],origins[-1])
        self.assertFalse(scroll.widget().autoFillBackground())
