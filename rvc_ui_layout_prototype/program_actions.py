"""Application settings commands, separate from model and audio ownership."""
from copy import deepcopy
import json
from pathlib import Path

from PySide6.QtCore import QUrl, QSignalBlocker
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QSystemTrayIcon, QApplication
from program_settings import (ACTIONS, preferences, ProgramSettingsDialog,
                              encode_backup, decode_backup, legacy_dormant_hotkey, restore_pair)
from widgets import AppMessageDialog
from global_hotkeys import parse_hotkey
from model_settings import factory_settings, migrate_parameters
from backup_history import create_snapshot, list_snapshots, snapshot_path, read_document
from ui_i18n import tr, SUPPORTED_LANGUAGES
from error_text import describe_error


class ProgramActions:
    def _shortcut_editor_presets(self):
        visible = {item['id'] for item in self._visible_presets()}
        return [item for item in self.presets
                if item['id'] in visible or legacy_dormant_hotkey(item.get('hotkey', ''))]

    def _startup_actions(self):
        import main_window as module
        if module._BLOCKED_SETTINGS or self._settings_restart_required or getattr(self, '_skip_startup_actions', False):
            return
        if self.program_preferences.get('startup_mode') == 'file':
            self.enter_file_mode()
            return
        if not self._selected_preset():
            return
        if self.program_preferences['auto_start']:
            # Never start a fallback or a different selection made before this timer fired.
            saved_id = self.ui_state.get('preset_id')
            if not saved_id or saved_id != self.selected_preset_id or not self._is_visible_preset(saved_id):
                return
            self.on_start_clicked()
        else:
            self._request_backend_preload()

    def open_program_settings(self):
        if QApplication.activeModalWidget() is not None:
            return
        from widgets import FooterGainSlider
        from click_volume import VolumePopover
        for host in (self, getattr(self, '_mini_window', None)):
            if host is not None:
                for slider in host.findChildren(FooterGainSlider):
                    slider.collapse_editor()
                for panel in host.findChildren(VolumePopover):
                    panel.hide()
        mini = getattr(self, '_mini_window', None) if getattr(self, '_mini_mode', False) else None
        self.hotkeys.suspend()
        dialog = None
        try:
            dialog = ProgramSettingsDialog(self, parent=mini) if mini is not None else ProgramSettingsDialog(self)
            if mini is not None:
                # Position on the mini window's monitor without showing its hidden main owner.
                bounds = mini.screen().availableGeometry()
                center = mini.frameGeometry().center()
                dialog.move(max(bounds.left(), min(center.x() - dialog.width() // 2,
                                                   bounds.right() - dialog.width() + 1)),
                            max(bounds.top(), min(center.y() - dialog.height() // 2,
                                                  bounds.bottom() - dialog.height() + 1)))
            dialog.exec()
        finally:
            if not self._settings_restart_required:
                self.hotkeys.resume()
            self._update_hotkey_status()
            if dialog is not None:
                dialog.deleteLater()
            if mini is not None and getattr(self, '_mini_mode', False) and mini.isVisible():
                mini.sync()
                mini.raise_()
                mini.activateWindow()
        if dialog is not None and getattr(dialog, 'compute_restart_requested', False) is True:
            self.restart_for_compute()

    def restart_for_compute(self):
        """Restart so a saved processing-device choice takes effect (configs/compute_backend.py)."""
        tray = getattr(self, 'tray_controller', None)
        return tray.restart_application() if tray is not None else False

    def apply_program_preferences(self, value, close_to_tray, language, exclusive,
                                  sample_rate=None, sample_rate_mode=None, model_shortcuts=None,
                                  show_hidden_models=False, model_changes=None):
        import main_window as module
        value = preferences(value)
        if language not in SUPPORTED_LANGUAGES or self._settings_restart_required:
            raise ValueError('アプリを再起動してください。')
        state = self._collect_runtime_state()
        runtime_before = deepcopy(state)
        state.update(program=deepcopy(value), close_to_tray=bool(close_to_tray),
                     monitor_low_latency=value['low_latency_monitor'], monitor_delay_ms=value['monitor_delay_ms'],
                     language=language, wasapi_exclusive=bool(exclusive), converting=False)
        if sample_rate is not None:
            try:
                state['sample_rate'] = int(str(sample_rate).replace('Hz', '').strip())
            except ValueError:
                sample_rate = None
        if sample_rate_mode in ('model', 'device') and not self._current_audio_host_is_asio():
            state['sample_rate_mode'] = sample_rate_mode
        else:
            sample_rate_mode = None
        from sample_models import is_sample
        shown_before = self._sample_models_shown()
        shown_after = bool(value.get('show_sample_models', True))
        hiding = shown_before and not shown_after
        if hiding:
            if any(is_sample(item) and self._preset_in_use(item['id']) for item in self.presets):
                raise ValueError('変換中のサンプルモデルは非表示にできません。変換を停止してから変更してください。')
        from model_management import apply_model_edits
        updated_presets = apply_model_edits(self.presets, model_changes)
        details_changed = any(any(previous.get(key) != item.get(key) for key in ('name', 'icon_path'))
                              for previous, item in zip(self.presets, updated_presets))
        visibility_changed = False
        for previous, item in zip(self.presets, updated_presets):
            if bool(previous.get('hidden')) != bool(item.get('hidden')):
                visibility_changed = True
                if item.get('hidden') and self._preset_in_use(item['id']):
                    raise ValueError('変換中のモデルは非表示にできません。変換を停止してから非表示にしてください。')
            if item != previous:
                item['updated_at'] = self._timestamp()
        if model_shortcuts is not None:
            if set(model_shortcuts) != {item['id'] for item in self._shortcut_editor_presets()}:
                raise ValueError('モデル一覧が変更されました。設定を開き直してください。')
            for item in updated_presets:
                if item['id'] in model_shortcuts:
                    text = model_shortcuts[item['id']]
                    try:
                        parsed = parse_hotkey(text)[0]
                        if parsed != item.get('hotkey', ''):
                            item['hotkey'] = parsed
                    except ValueError:
                        # Keep an untouched legacy value dormant until the owner edits it.
                        if (text != item.get('hotkey') or self._is_visible_preset(item['id'])
                                or not legacy_dormant_hotkey(text)):
                            raise
        # Compatibility for callers requesting all hidden models at once.
        showing_hidden = bool(show_hidden_models) and any(item.get('hidden') is True for item in updated_presets)
        if showing_hidden:
            for item in updated_presets:
                if item.get('hidden') is True:
                    del item['hidden']
                    item['updated_at'] = self._timestamp()
        bindings = {item['id']: item.get('hotkey', '') for item in updated_presets
                    if item.get('hidden') is not True and (shown_after or not is_sample(item))}
        bindings.update({'app:' + key: value['shortcuts'].get(key, '') for key in ACTIONS})

        def commit(normalized):
            value['shortcuts'] = {key: normalized['app:' + key] for key in ACTIONS}
            state['program'] = deepcopy(value)
            for previous, item in zip(self.presets, updated_presets):
                # An unchanged empty editor must not rewrite a legacy preset.
                if (model_shortcuts is not None and item['id'] in normalized
                        and normalized[item['id']] != item.get('hotkey', '')):
                    item['hotkey'] = normalized[item['id']]
                if item.get('hotkey', '') != previous.get('hotkey', ''):
                    item['updated_at'] = self._timestamp()
            # Commit staged model edits and preferences together, with rollback on failure.
            if updated_presets != self.presets:
                restore_pair(module.PRESETS_PATH, module.UI_STATE_PATH, updated_presets, state,
                             module._atomic_write_json)
            else:
                module._atomic_write_json(module.UI_STATE_PATH, state)

        self.hotkeys.replace_all(bindings, commit)
        self.presets = updated_presets
        self.program_preferences = value
        from ui_i18n import set_tooltips_enabled
        set_tooltips_enabled(value['show_tooltips'])
        from theme_manager import set_dark
        set_dark(value['dark_mode'])
        self.close_to_tray = bool(close_to_tray)
        self.hotkeys.set_paused(not value['hotkeys_enabled'])
        with QSignalBlocker(self.language_combo), QSignalBlocker(self.wasapi_exclusive_check), \
                QSignalBlocker(self.sample_rate_combo), QSignalBlocker(self.sample_mode_group):
            self.language_combo.setCurrentIndex(SUPPORTED_LANGUAGES.index(language))
            self.wasapi_exclusive_check.setChecked(bool(exclusive))
            if sample_rate is not None:
                self.sample_rate_combo.setCurrentText(str(sample_rate))
            if sample_rate_mode is not None:
                (self.sample_device_rate_radio if sample_rate_mode == 'device'
                 else self.sample_model_rate_radio).setChecked(True)
        self.on_language_changed(SUPPORTED_LANGUAGES.index(language))
        if visibility_changed and self.selected_preset_id and not self._is_visible_preset(self.selected_preset_id):
            self.selected_preset_id = None
            self.is_editing_preset = False
            if self.backend_controller.is_preloading:
                self.backend_controller.stop()
            self.update_current_model()
        if shown_before != shown_after:
            self._after_sample_visibility_change()
        elif showing_hidden or visibility_changed or details_changed:
            self.refresh_preset_area()
        if details_changed:
            selected = self._selected_preset() or {}
            if hasattr(self, 'current_name_label'):
                self.current_name_label.setText(selected.get('name') or tr('未選択'))
            for name in ('current_avatar', 'footer_avatar'):
                widget = getattr(self, name, None)
                if widget is not None:
                    widget.set_icon(selected.get('icon_path', ''))
            self.current_paths['icon_path'] = selected.get('icon_path', '')
            mini = getattr(self, '_mini_window', None)
            if mini is not None:
                mini.sync()
        if model_changes:
            if self._file_mode_active():
                self._sync_file_controls()
            else:
                self._set_edit_enabled(self._selected_preset() is not None)
        current = self._collect_runtime_state()
        # Preferences contain normalized shortcut strings and other UI-only data.
        # Audio preferences are also exposed as top-level runtime fields.
        ui_only = {'program', 'language', 'tray_notice_seen', 'model_name', 'icon_path'}
        unchanged_audio = ({k: v for k, v in current.items() if k not in ui_only}
                           == {k: v for k, v in runtime_before.items() if k not in ui_only})
        if model_changes and unchanged_audio:
            self.runtime_state = current
        else:
            self._sync_runtime_state()

    def _on_program_shortcut(self, key):
        if self._settings_restart_required:
            return
        if getattr(self, '_file_mode', False) and key in ('convert', 'output', 'monitor', 'passthrough'):
            return  # realtime controls; the file mode is converted with its own button
        if key == 'convert':
            controller = self.backend_controller
            if controller.is_running or controller.is_starting:
                self.on_stop_clicked()
            else:
                self.on_start_clicked()
        elif key in ('output', 'monitor'):
            getattr(self.footer_mode_switch, key + '_button').click()
        elif key == 'passthrough':
            button = getattr(self, 'passthrough_button', None)
            if button is not None:
                button.setChecked(not button.isChecked())
        elif key == 'window':
            if getattr(self, '_mini_mode', False):
                mini = self._mini_window
                if mini.isVisible() and QSystemTrayIcon.isSystemTrayAvailable():
                    mini.hide()
                else:
                    mini.show()
                    mini.raise_()
                    mini.activateWindow()
                return
            if self.isVisible() and QSystemTrayIcon.isSystemTrayAvailable():
                self.hide()
            else:
                self.showNormal()
                self.raise_()
                self.activateWindow()
        elif key == 'mini':
            self.toggle_mini_mode()
        elif key == 'pause':
            old = self.program_preferences['hotkeys_enabled']
            self.program_preferences['hotkeys_enabled'] = not old
            if self._save_ui_state():
                self.hotkeys.set_paused(old)
            else:
                self.program_preferences['hotkeys_enabled'] = old

    def backup_all_settings(self):
        import main_window as module
        path, _ = QFileDialog.getSaveFileName(self, tr('設定をエクスポート'),
                                             'Blackwhale-settings.json', 'JSON (*.json)')
        if not path:
            return
        try:
            module._atomic_write_json(Path(path), self._backup_document())
        except (OSError, ValueError) as exc:
            AppMessageDialog('保存できませんでした', describe_error(exc), self).exec()

    def restore_all_settings(self, path=None):
        import main_window as module
        controller = self.backend_controller
        offline = getattr(self, 'file_conversion', None)
        if (controller.is_running or controller.is_starting or controller.is_preloading
                or (offline is not None and offline.is_running)):
            AppMessageDialog('バックアップから復元', '変換とモデル読込を停止してから復元してください。', self).exec()
            return False
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, tr('設定をインポート'), '', 'JSON (*.json)')
        if not path:
            return False
        try:
            presets, state = decode_backup(read_document(path))
            protected = any(p.resolve() in module._BLOCKED_SETTINGS for p in (module.PRESETS_PATH, module.UI_STATE_PATH))
            blocked_before = dict(module._BLOCKED_SETTINGS) if protected else {}
            prompt = ('破損した設定ファイルを復旧用に保存してから、選択した正常なバックアップを復元します。' if protected else
                      '現在の状態を自動バックアップしてから、選択したバックアップを復元します。')
            if not AppMessageDialog('バックアップから復元',
                    prompt,
                    self, confirm=True).exec():
                return False
            if not protected:
                self.create_history_backup('復元前')
            state['program'] = preferences(state.get('program'))
            state['converting'] = False
            old_presets = deepcopy(self.presets)
            old_state = self._collect_runtime_state()
            old_state['close_to_tray'] = self.close_to_tray
            # A failed live restore must survive the next ordinary save, including
            # the mini-window geometry and both offline output folders.
            old_state.update(self._ui_state_sections())
            old_defaults = self._model_settings_defaults
            # Recheck idle after the confirmation (a worker may still be retiring).
            controller.reset_for_settings_restore()
            from sample_models import is_sample
            show_samples = state['program']['show_sample_models']
            bindings = {item['id']: item.get('hotkey', '') for item in presets
                        if item.get('hidden') is not True and (show_samples or not is_sample(item))}
            bindings.update({'app:' + key: state['program']['shortcuts'].get(key, '') for key in ACTIONS})
            runtime_touched = False

            def apply_runtime():
                nonlocal runtime_touched
                runtime_touched = True
                self._apply_live_backup(presets, state)

            def commit(normalized):
                for item in presets:
                    if item['id'] in normalized:
                        item['hotkey'] = normalized[item['id']]
                state['program']['shortcuts'] = {key: normalized['app:' + key] for key in ACTIONS}
                if protected:
                    from settings_recovery import restore_protected_pair
                    restore_protected_pair(module, presets, state, apply_runtime)
                else:
                    restore_pair(module.PRESETS_PATH, module.UI_STATE_PATH, presets, state,
                                 module._atomic_write_json, apply_runtime=apply_runtime)

            try:
                self.hotkeys.replace_all(bindings, commit)
            except Exception:
                if runtime_touched:
                    try:
                        self._apply_live_backup(old_presets, old_state)
                        self._model_settings_defaults = old_defaults
                    except Exception:
                        # Disk recovery and the automatic snapshot remain intact.
                        # Never permit conversion with a partly rolled-back UI.
                        self._settings_restart_required = True
                        self.centralWidget().setEnabled(False)
                        self.hotkeys.suspend()
                        raise RuntimeError('復元できませんでした。元の設定を保護しました。アプリを再起動してください。')
                raise
            for path, entry in blocked_before.items():
                if module._BLOCKED_SETTINGS.get(path) == entry:
                    module._BLOCKED_SETTINGS.pop(path, None)
        except Exception as exc:
            AppMessageDialog('復元できませんでした', describe_error(exc), self).exec()
            return False
        self.hotkeys.set_paused(not self.program_preferences['hotkeys_enabled'])
        self._update_hotkey_status()
        self.statusBar().showMessage(tr('設定を復元しました。再起動せずに使用できます。'), 10000)
        return True

    def _apply_live_backup(self, presets, saved):
        """Rebuild every owner of restored state while callbacks/persistence are gated.

        No auto-start/preload: model preparation occurs on the next explicit
        conversion or model selection. Missing devices stay explicitly missing.
        """
        from ui_i18n import set_language
        from theme_manager import set_dark
        # Old/partial backup files get explicit defaults, never current-model data.
        state = factory_settings()
        state.update(language='ja_JP', close_to_tray=True, wasapi_exclusive=False,
                     sample_rate=48000, sample_rate_mode='model', output_mode='raw',
                     audio_host='', audio_input='', audio_output='', audio_monitor='',
                     audio_input_index=None, audio_output_index=None, audio_monitor_index=None,
                     audio_monitor_host='', monitor_volume=1.0, preset_id=None)
        state.update(deepcopy(saved))
        # Migrate before filling defaults: otherwise the default split pair wins
        # over a restored legacy combined fade value.
        state['parameters'] = dict(factory_settings()['parameters'], **migrate_parameters(saved.get('parameters', {})))
        self._restoring_settings = self._applying_model_settings = True
        try:
            self.presets = deepcopy(presets)
            self.ui_state = deepcopy(state)
            self.runtime_state = deepcopy(state)
            self.program_preferences = preferences(state.get('program'))
            self.close_to_tray = bool(state['close_to_tray'])
            self.language = set_language(state['language'])
            self.selected_preset_id = next((p['id'] for p in presets if p['id'] == state['preset_id']), None)
            self.is_editing_preset = False
            self.current_paths = dict(model_path='', index_path='', icon_path='')
            self._model_settings_defaults = factory_settings()
            self.is_converting = False
            self._processing_state, self._processing_reason = 'idle', ''
            self._monitor_status = ''
            self._skip_startup_actions = True
            self.refresh_preset_area()
            self.update_current_model()
            # Enumerate only; never call reset_audio_devices / terminate PortAudio.
            with QSignalBlocker(self.audio_monitor_combo):
                self.audio_monitor_combo.clear()
            self._monitor_populated = False
            self.refresh_monitor_devices()
            if not state['audio_host']:
                with QSignalBlocker(self.audio_host_combo):
                    self.audio_host_combo.setCurrentIndex(0)
            self._apply_ui_state(state)
            # Restoration is exact even when values differ by a single step.
            for row in self._model_slider_rows():
                if row.title in state['parameters']:
                    value = max(row.minimum, min(row.maximum, state['parameters'][row.title]))
                    row.slider.setValue(int(round((value-row.minimum)/row.step)))
            # The fade row displays the combined value in integrated mode, not
            # the overlap stored in parameters. Restore its mode-aware state last.
            self.fade_controls.load(state)
            with QSignalBlocker(self.language_combo):
                self.language_combo.setCurrentIndex(SUPPORTED_LANGUAGES.index(self.language))
            set_dark(self.program_preferences['dark_mode'])
            self.on_language_changed(SUPPORTED_LANGUAGES.index(self.language), persist=False)
            self._set_footer_checked(False)
            self.footer_inference_label.set_formatted_text('推論\n{ms}ms', ms=0)
            self.footer_io_delay_label.setText(tr('入出力\n--'))
            self.footer_delay_label.setText(tr('総遅延\n--'))
            self._on_processing_status_changed('idle', '', False)
            self.update_responsive_layout(self.width(), self.height())
        finally:
            self._restoring_settings = self._applying_model_settings = False
        if getattr(self, 'file_card_frame', None) is not None:
            # An already built file mode shows the restored folder/format and model values.
            self._restore_file_state()
            self._sync_file_settings_from_model()
        self._sync_runtime_state()

    def _backup_document(self):
        state = self._collect_runtime_state()
        state.update(close_to_tray=self.close_to_tray, converting=False)
        # Same sections as the saved settings file (file-conversion folder/format, mini window).
        state.update(self._ui_state_sections())
        # ui_state owns the live controls. A preset owns its last explicit save.
        return encode_backup(self.presets, state)

    def _history_directory(self):
        import main_window as module
        return module.UI_STATE_PATH.parent / 'backups'

    def history_backups(self):
        return list_snapshots(self._history_directory())

    def create_history_backup(self, reason='手動バックアップ'):
        import main_window as module
        if self._settings_restart_required:
            raise ValueError('アプリを再起動してください。')
        return create_snapshot(self._history_directory(), self._backup_document(), reason, module._atomic_write_json)

    def restore_history_backup(self, identifier):
        try:
            path = snapshot_path(self._history_directory(), identifier)
        except ValueError as exc:
            AppMessageDialog('復元できませんでした', tr(describe_error(exc)), self).exec()
            return False
        return self.restore_all_settings(path)

    def open_logs_folder(self):
        from realtime_backend import BACKEND_LOG_PATH
        path = BACKEND_LOG_PATH.parent
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
