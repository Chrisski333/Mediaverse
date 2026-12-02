"""Video-Ausgabe über die libmpv-Render-API (OpenGL) – funktioniert unter Windows, macOS und Linux."""

from __future__ import annotations

import ctypes

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QOpenGLContext
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from mediaverse.core.mpv_backend import load_mpv


class VideoWidget(QOpenGLWidget):
    _frameReady = Signal()
    doubleClicked = Signal()
    clicked = Signal()
    mouseMoved = Signal()

    def __init__(self, player, parent=None) -> None:
        super().__init__(parent)
        self.player = player
        self._ctx = None
        self._proc_fn = None
        self.setObjectName("VideoArea")
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumSize(160, 90)
        self._frameReady.connect(self.update, Qt.QueuedConnection)
        self._click_timer = QTimer(self, singleShot=True, interval=220)
        self._click_timer.timeout.connect(self.clicked.emit)

    # ------------------------------------------------------------------ OpenGL

    def initializeGL(self) -> None:
        mpv = load_mpv()
        if mpv is None or self.player.mpv is None:
            return

        def get_proc_address(_ctx, name):  # noqa: ANN001
            glctx = QOpenGLContext.currentContext()
            if glctx is None:
                return 0
            addr = glctx.getProcAddress(name.decode("utf-8") if isinstance(name, bytes) else name)
            try:
                return int(addr) if addr else 0
            except TypeError:  # VoidPtr in manchen PySide6-Versionen
                return int(ctypes.cast(addr, ctypes.c_void_p).value or 0)

        self._proc_fn = mpv.MpvGlGetProcAddressFn(get_proc_address)
        try:
            self._ctx = mpv.MpvRenderContext(
                self.player.mpv, "opengl",
                opengl_init_params={"get_proc_address": self._proc_fn},
            )
            self._ctx.update_cb = self._frameReady.emit
            self.player.render_ready = True
        except Exception as exc:  # pragma: no cover - abhängig von Grafiktreiber
            self._ctx = None
            self.player.error.emit(f"Videoausgabe konnte nicht initialisiert werden: {exc}")

    def paintGL(self) -> None:
        if self._ctx is None:
            from PySide6.QtGui import QOpenGLFunctions

            f = QOpenGLFunctions(QOpenGLContext.currentContext())
            f.glClearColor(0, 0, 0, 1)
            f.glClear(0x00004000)
            return
        ratio = self.devicePixelRatioF()
        w, h = int(self.width() * ratio), int(self.height() * ratio)
        self._ctx.render(flip_y=True, opengl_fbo={"w": w, "h": h, "fbo": self.defaultFramebufferObject()})

    def release(self) -> None:
        if self._ctx is not None:
            self.makeCurrent()
            try:
                self._ctx.update_cb = None
                self._ctx.free()
            except Exception:
                pass
            self._ctx = None
            self.doneCurrent()

    # ------------------------------------------------------------------ Maus

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: ANN001
        self._click_timer.stop()
        self.doubleClicked.emit()

    def mouseReleaseEvent(self, event) -> None:  # noqa: ANN001
        if event.button() == Qt.LeftButton:
            self._click_timer.start()

    def mouseMoveEvent(self, event) -> None:  # noqa: ANN001
        self.mouseMoved.emit()
        super().mouseMoveEvent(event)
