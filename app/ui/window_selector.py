from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import List, Optional

from PySide6.QtCore import Qt, QTimer, Signal, Slot
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.utils.windows import get_window_title, is_window_visible, is_window_minimized

LOG = logging.getLogger(__name__)


@dataclass
class WindowInfo:
    """Information about a window."""
    hwnd: int
    title: str
    process_name: str
    is_visible: bool
    is_minimized: bool
    rect: tuple  # (left, top, right, bottom)
    
    @property
    def display_name(self) -> str:
        status = []
        if self.is_minimized:
            status.append("minimized")
        if not self.is_visible:
            status.append("hidden")
        status_str = f" [{', '.join(status)}]" if status else ""
        return f"{self.title} ({self.process_name}){status_str}"


class WindowEnumerator:
    """Enumerate top-level windows and filter for Teams candidates."""
    
    @staticmethod
    def enumerate_windows() -> List[WindowInfo]:
        """Get all top-level windows."""
        import ctypes
        from ctypes import wintypes
        
        user32 = ctypes.windll.user32
        
        windows = []
        
        def callback(hwnd, lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            
            # Get window title
            length = user32.GetWindowTextLengthW(hwnd)
            if length == 0:
                return True
                
            title_buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, title_buf, length + 1)
            title = title_buf.value
            
            # Get process name
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            process_name = ""
            try:
                import psutil
                proc = psutil.Process(pid.value)
                process_name = proc.name()
            except Exception:
                pass
            
            # Get window rect
            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            
            is_minimized = user32.IsIconic(hwnd)
            is_visible = user32.IsWindowVisible(hwnd)
            
            windows.append(WindowInfo(
                hwnd=hwnd,
                title=title,
                process_name=process_name,
                is_visible=is_visible,
                is_minimized=is_minimized,
                rect=(rect.left, rect.top, rect.right, rect.bottom),
            ))
            return True
        
        # Enumerate windows
        EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows(EnumWindowsProc(callback), 0)
        
        return windows
    
    @staticmethod
    def filter_teams_windows(windows: List[WindowInfo]) -> List[WindowInfo]:
        """Filter windows likely to be Teams meeting windows."""
        teams_keywords = [
            "teams", "meeting", "call", "microsoft teams", 
            "ms-teams", "teams meeting"
        ]
        
        candidates = []
        for w in windows:
            title_lower = w.title.lower()
            proc_lower = w.process_name.lower()
            
            # Check process name
            if "teams" in proc_lower or "ms-teams" in proc_lower:
                candidates.append(w)
                continue
                
            # Check title keywords
            for kw in teams_keywords:
                if kw in title_lower:
                    candidates.append(w)
                    break
        
        return candidates


class WindowSelectorDialog(QDialog):
    """Dialog for selecting the Teams window to monitor."""
    
    window_selected = Signal(int)  # hwnd
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Select Teams Window")
        self.resize(700, 500)
        self.setWindowFlags(
            self.windowFlags() | Qt.WindowType.WindowStaysOnTopHint
        )
        
        self._windows: List[WindowInfo] = []
        self._selected_hwnd: Optional[int] = None
        
        self._build_ui()
        self._refresh_windows()
        
        # Auto-refresh timer
        self._refresh_timer = QTimer(self)
        self._refresh_timer.timeout.connect(self._refresh_windows)
        self._refresh_timer.start(5000)  # Refresh every 5 seconds
        
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        
        # Header
        header = QLabel("Select the Teams meeting window to monitor:")
        header.setWordWrap(True)
        layout.addWidget(header)
        
        # Filter controls
        filter_layout = QHBoxLayout()
        filter_layout.addWidget(QLabel("Filter:"))
        self._filter_combo = QComboBox()
        self._filter_combo.addItems(["All windows", "Teams candidates only", "Visible only"])
        self._filter_combo.currentIndexChanged.connect(self._apply_filter)
        filter_layout.addWidget(self._filter_combo)
        filter_layout.addStretch()
        
        self._refresh_btn = QPushButton("Refresh")
        self._refresh_btn.clicked.connect(self._refresh_windows)
        filter_layout.addWidget(self._refresh_btn)
        layout.addLayout(filter_layout)
        
        # Window list
        self._list = QListWidget()
        self._list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._list.itemDoubleClicked.connect(self._on_double_click)
        self._list.itemSelectionChanged.connect(self._on_selection_changed)
        layout.addWidget(self._list)
        
        # Preview area
        self._preview_label = QLabel("Select a window to preview")
        self._preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._preview_label.setMinimumHeight(100)
        self._preview_label.setStyleSheet("border: 1px solid #ccc; background: #f5f5f5;")
        layout.addWidget(self._preview_label)
        
        # Buttons
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | 
            QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        self._ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self._ok_button.setEnabled(False)
        layout.addWidget(buttons)
        
    def _refresh_windows(self) -> None:
        """Refresh the window list."""
        current_selection = self._list.currentRow()
        self._list.clear()
        
        try:
            all_windows = WindowEnumerator.enumerate_windows()
            self._windows = WindowEnumerator.filter_teams_windows(all_windows)
            
            for w in self._windows:
                item = QListWidgetItem(w.display_name)
                item.setData(Qt.ItemDataRole.UserRole, w.hwnd)
                # Add icon based on state
                if w.is_minimized:
                    item.setToolTip("Window is minimized - may not capture correctly")
                elif not w.is_visible:
                    item.setToolTip("Window is not visible")
                self._list.addItem(item)
                
            # Restore selection if possible
            if current_selection >= 0 and current_selection < self._list.count():
                self._list.setCurrentRow(current_selection)
                
            LOG.info(f"Found {len(self._windows)} Teams candidate windows")
        except Exception as e:
            LOG.exception("Failed to enumerate windows")
    
    def _apply_filter(self, index: int) -> None:
        """Apply filter to window list."""
        filter_mode = index
        for i in range(self._list.count()):
            item = self._list.item(i)
            hwnd = item.data(Qt.ItemDataRole.UserRole)
            window = next((w for w in self._windows if w.hwnd == hwnd), None)
            
            if window is None:
                item.setHidden(True)
                continue
                
            if filter_mode == 1:  # Teams candidates only
                item.setHidden(False)  # Already filtered
            elif filter_mode == 2:  # Visible only
                item.setHidden(not window.is_visible or window.is_minimized)
            else:
                item.setHidden(False)
    
    def _on_selection_changed(self) -> None:
        """Handle selection change."""
        selected = self._list.selectedItems()
        if selected:
            self._selected_hwnd = selected[0].data(Qt.ItemDataRole.UserRole)
            self._ok_button.setEnabled(True)
            self._update_preview(self._selected_hwnd)
        else:
            self._selected_hwnd = None
            self._ok_button.setEnabled(False)
            self._preview_label.setText("Select a window to preview")
    
    def _on_double_click(self, item: QListWidgetItem) -> None:
        """Handle double-click to accept."""
        self._selected_hwnd = item.data(Qt.ItemDataRole.UserRole)
        self._accept()
    
    def _update_preview(self, hwnd: int) -> None:
        """Update preview with window thumbnail."""
        try:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            
            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            
            # Try to capture a thumbnail using PrintWindow
            import win32gui
            import win32ui
            import win32con
            
            # This is a simplified preview - just show info
            window = next((w for w in self._windows if w.hwnd == hwnd), None)
            if window:
                info = (
                    f"Title: {window.title}\n"
                    f"Process: {window.process_name}\n"
                    f"Size: {w}x{h}\n"
                    f"Position: ({rect.left}, {rect.top})\n"
                    f"Minimized: {'Yes' if window.is_minimized else 'No'}\n"
                    f"Visible: {'Yes' if window.is_visible else 'No'}"
                )
                self._preview_label.setText(info)
        except Exception as e:
            self._preview_label.setText(f"Preview unavailable: {e}")
    
    def _accept(self) -> None:
        if self._selected_hwnd:
            self.window_selected.emit(self._selected_hwnd)
            self.accept()
    
    def get_selected_hwnd(self) -> Optional[int]:
        return self._selected_hwnd
    
    def closeEvent(self, event) -> None:
        self._refresh_timer.stop()
        super().closeEvent(event)


class WindowSelectorWidget(QWidget):
    """Inline widget for window selection (for settings panel)."""
    
    window_selected = Signal(int)
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self._selected_hwnd: Optional[int] = None
        self._build_ui()
        self._refresh_windows()
    
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        
        # Current selection
        self._current_label = QLabel("No window selected")
        layout.addWidget(self._current_label)
        
        # Select button
        self._select_btn = QPushButton("Select Teams Window...")
        self._select_btn.clicked.connect(self._open_selector)
        layout.addWidget(self._select_btn)
        
        # Refresh button
        self._refresh_btn = QPushButton("Refresh List")
        self._refresh_btn.clicked.connect(self._refresh_windows)
        layout.addWidget(self._refresh_btn)
    
    def _open_selector(self) -> None:
        dialog = WindowSelectorDialog(self)
        dialog.window_selected.connect(self._on_window_selected)
        dialog.exec()
    
    @Slot(int)
    def _on_window_selected(self, hwnd: int) -> None:
        self._selected_hwnd = hwnd
        self._update_display()
        self.window_selected.emit(hwnd)
    
    def _refresh_windows(self) -> None:
        """Just update the display - actual refresh happens in dialog."""
        pass
    
    def _update_display(self) -> None:
        if self._selected_hwnd:
            title = get_window_title(self._selected_hwnd) or "Unknown"
            self._current_label.setText(f"Selected: {title}")
        else:
            self._current_label.setText("No window selected")
    
    def get_selected_hwnd(self) -> Optional[int]:
        return self._selected_hwnd