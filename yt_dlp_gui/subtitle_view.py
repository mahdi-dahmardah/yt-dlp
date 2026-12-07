"""Subtitle controls shown after the link is inspected."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QFrame, QHeaderView, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .queue_view import label
from .subtitles import LANGUAGE_NAMES, SubtitleOptions


class SubtitleView(QWidget):
    options_changed = Signal()
    layout_changed = Signal()

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        panel = QFrame()
        panel.setObjectName('scheduleCard')
        column = QVBoxLayout(panel)
        column.setContentsMargins(12, 10, 12, 10)
        self.enabled = QCheckBox('دانلود زیرنویس')
        self.enabled.toggled.connect(self.toggle_settings)
        column.addWidget(self.enabled)

        self.settings = QWidget()
        settings_layout = QVBoxLayout(self.settings)
        settings_layout.setContentsMargins(0, 0, 0, 0)
        self.hint = label(role='hint')
        self.hint.setWordWrap(True)
        settings_layout.addWidget(self.hint)
        self.languages = QTableWidget(0, 2)
        self.languages.setHorizontalHeaderLabels(['زبان‌های زیرنویس', 'نوع'])
        self.languages.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.languages.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.languages.verticalHeader().hide()
        self.languages.setMaximumHeight(150)
        self.languages.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.languages.itemChanged.connect(self.update_output)
        settings_layout.addWidget(self.languages)
        self.automatic = QCheckBox('اگر زیرنویس آماده نبود، زیرنویس خودکار را هم بگیر')
        self.automatic.toggled.connect(self.update_language_availability)
        settings_layout.addWidget(self.automatic)
        column.addWidget(self.settings)
        self.settings.hide()
        layout.addWidget(panel)
        self.output = label(role='hint')
        self.output.setWordWrap(True)
        self.output.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.output)
        self.update_output()

    def set_catalogue(self, catalogue):
        """A null catalogue means that availability will be checked per video."""
        self.languages.blockSignals(True)
        self.languages.setRowCount(0)
        if catalogue is None:
            catalogue = {code: (name, None) for code, name in LANGUAGE_NAMES.items()}
            hint = 'زبان‌های دلخواه را انتخاب کنید. دسترسی زیرنویس برای هر ویدئو جداگانه بررسی می‌شود.'
        else:
            hint = 'زبان‌های موجود برای این ویدئو را انتخاب کنید.' if catalogue else 'برای این ویدئو زیرنویسی یافت نشد.'
        self.hint.setText(hint)
        common = {code: rank for rank, code in enumerate(LANGUAGE_NAMES)}
        codes = sorted(catalogue, key=lambda code: (common.get(code, len(common)), catalogue[code][1] is True, code))
        self.languages.setRowCount(len(codes))
        for row, code in enumerate(codes):
            name, auto_only = catalogue[code]
            local_name = LANGUAGE_NAMES.get(code) or name
            item = QTableWidgetItem(f'{local_name}  (\u2066{code}\u2069)' if local_name else code)
            item.setData(Qt.ItemDataRole.UserRole, (code, auto_only))
            item.setCheckState(Qt.CheckState.Unchecked)
            self.languages.setItem(row, 0, item)
            kind = 'فقط خودکار' if auto_only else 'آماده' if auto_only is False else 'بسته به ویدئو'
            self.languages.setItem(row, 1, QTableWidgetItem(kind))
        self.languages.blockSignals(False)
        self.update_language_availability()

    def toggle_settings(self):
        self.settings.setVisible(self.enabled.isChecked())
        self.update_output()
        self.layout_changed.emit()

    def update_language_availability(self):
        self.languages.blockSignals(True)
        for row in range(self.languages.rowCount()):
            item = self.languages.item(row, 0)
            _, auto_only = item.data(Qt.ItemDataRole.UserRole)
            flags = Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable
            if not auto_only or self.automatic.isChecked():
                flags |= Qt.ItemFlag.ItemIsEnabled
            item.setFlags(flags)
            self.languages.item(row, 1).setFlags(flags & ~Qt.ItemFlag.ItemIsUserCheckable)
        self.languages.blockSignals(False)
        self.update_output()

    def preferences(self):
        if not self.enabled.isChecked():
            return SubtitleOptions()
        codes = []
        for row in range(self.languages.rowCount()):
            item = self.languages.item(row, 0)
            if item.flags() & Qt.ItemFlag.ItemIsEnabled and item.checkState() == Qt.CheckState.Checked:
                codes.append(item.data(Qt.ItemDataRole.UserRole)[0])
        return SubtitleOptions(tuple(codes), self.automatic.isChecked())

    def update_output(self):
        preferences = self.preferences()
        if not self.enabled.isChecked():
            text = 'فایل خروجی: فقط ویدئو'
        elif not preferences.languages:
            text = 'دست‌کم یک زبان انتخاب کنید.'
        else:
            suffixes = '، '.join(f'\u2066.{code}.srt\u2069' for code in preferences.languages)
            text = f'فایل خروجی: ویدئو و زیرنویس جداگانه ({suffixes})\nاگر زیرنویس در دسترس نباشد، ویدئو دانلود می‌شود.'
        self.output.setText(text)
        self.options_changed.emit()
