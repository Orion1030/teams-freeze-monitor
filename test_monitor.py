"""Manual hardware test: monitor a real Teams window for 15 seconds.

Run directly (not via pytest):  python test_monitor.py
"""
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')


def main() -> None:
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QTimer
    app = QApplication([])

    import ctypes
    from ctypes import windll, WINFUNCTYPE, c_int, c_bool, c_void_p, create_unicode_buffer

    user32 = windll.user32
    EnumWindowsProc = WINFUNCTYPE(c_bool, c_int, c_void_p)

    found_hwnds = []

    def enum_windows_proc(hwnd, lParam):
        if user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buff = create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buff, length + 1)
                title = buff.value
                if 'teams' in title.lower():
                    found_hwnds.append(hwnd)
        return True

    callback = EnumWindowsProc(enum_windows_proc)
    user32.EnumWindows(callback, 0)

    if not found_hwnds:
        print('No Teams window found')
        return

    hwnd = found_hwnds[0]
    print(f'Testing with HWND: {hwnd}')

    from app.core.monitor import FreezeMonitor, MonitorConfig

    config = MonitorConfig(
        target_hwnd=hwnd,
        monitor_index=1,
        capture_fps=30,
        analysis_interval_ms=250,
        freeze_threshold=1.0,
        recovery_threshold=5.0,
        buffer_limit=20,
    )

    monitor = FreezeMonitor(config, None)

    def on_state(snapshot):
        score = f"{snapshot.score:.2f}" if snapshot.score is not None else "-"
        print(f'State: status={snapshot.status.value}, overlay_visible={snapshot.overlay_visible}, '
              f'mad={score}, buffered={snapshot.buffered_frames}, has_last_valid={snapshot.has_last_valid}')

    def on_log(msg):
        print(f'Log: {msg}')

    monitor.state_changed.connect(on_state)
    monitor.log_message.connect(on_log)

    monitor.start()
    print('Monitor started')

    def stop_test():
        monitor.stop()
        print('Monitor stopped')
        app.quit()

    QTimer.singleShot(15000, stop_test)
    app.exec()


if __name__ == "__main__":
    main()
