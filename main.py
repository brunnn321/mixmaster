"""MixMaster v0.1 — punto de entrada.

Uso:  python main.py
"""

import faulthandler
import os
import sys
from pathlib import Path

# Instalado en otra PC: ffmpeg viaja en bin/ junto a la app (librosa lo busca en el PATH).
_BIN = Path(__file__).resolve().parent / "bin"
if _BIN.is_dir():
    os.environ["PATH"] = str(_BIN) + os.pathsep + os.environ.get("PATH", "")

from mixmaster.app_paths import ensure_app_dirs, LOGS_DIR
from mixmaster.logger import get_logger

log = get_logger("mixmaster.main")

_instancia_lock = None  # QSharedMemory que mantiene vivo el candado de instancia única

# Crashes nativos (segfault de Qt/audio) no pasan por logging normal —
# faulthandler vuelca el traceback de bajo nivel a este archivo aparte.
LOGS_DIR.mkdir(parents=True, exist_ok=True)
_crash_log = open(LOGS_DIR / "crash.log", "a", encoding="utf-8")
faulthandler.enable(file=_crash_log)


def _traer_al_frente(ventana) -> None:
    """Windows abre la ventana detrás de la que tiene el foco (pasó al lanzar
    MM-01 desde otra app). Un toque de ALT habilita el cambio de foco y
    SetForegroundWindow la pone adelante."""
    ventana.raise_()
    ventana.activateWindow()
    if sys.platform != "win32":
        return
    try:
        import ctypes
        u32 = ctypes.windll.user32
        u32.keybd_event(0x12, 0, 0, 0)       # ALT abajo
        u32.keybd_event(0x12, 0, 2, 0)       # ALT arriba
        u32.SetForegroundWindow(int(ventana.winId()))
    except Exception:
        log.debug("No se pudo traer la ventana al frente")


def main() -> int:
    """Arranca la app: settings, primera configuración si toca, ventana."""
    ensure_app_dirs()

    # Windows: identidad propia de la app (si no, las notificaciones dicen "Python").
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Anthropic.MixMaster")
        except Exception:
            log.debug("No se pudo fijar el AppUserModelID de Windows")

    from PySide6.QtCore import QCoreApplication, Qt
    from PySide6.QtWidgets import QApplication

    # Qt WebEngine (interfaz MM-01) exige compartir contextos OpenGL y fijarlo
    # ANTES de crear la QApplication. No afecta a la interfaz clásica.
    QCoreApplication.setAttribute(Qt.AA_ShareOpenGLContexts)

    from mixmaster.settings import Settings
    from mixmaster.ui.first_run import ejecutar_primera_configuracion
    from mixmaster.ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("MixMaster")
    app.setApplicationDisplayName("MixMaster")

    # Rediseño visual (2026-09-04): un solo QSS a nivel app para que TODOS
    # los diálogos (Historial, Notas, Null test, A/B ciego, Convertidor,
    # Settings, primer inicio) hereden el mismo lenguaje visual sin tocarlos
    # uno por uno — ver mixmaster/ui/tema.py::QSS_APP.
    from mixmaster.ui import tema
    app.setStyleSheet(tema.QSS_APP)

    # Instancia única: si ya hay una abierta, avisar y salir (no abrir otra).
    from PySide6.QtCore import QSharedMemory
    global _instancia_lock
    _instancia_lock = QSharedMemory("MixMaster_SingleInstance_v1")
    if not _instancia_lock.create(1):
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.information(
            None, "MixMaster",
            "MixMaster ya se está ejecutando.\nBusca la ventana abierta.")
        log.info("Segunda instancia bloqueada — ya hay una abierta")
        return 0

    from pathlib import Path

    from PySide6.QtGui import QIcon
    icono = Path(__file__).parent / "assets" / "icon.ico"
    if icono.exists():
        app.setWindowIcon(QIcon(str(icono)))

    settings = Settings()

    # <herramientas>  (el instalador mini quita este bloque)
    # Arranca la pantalla única (estudio_web.py). `--clasica`: la ventana de pasos;
    # `--consola`: la MM-01. Si falta el navegador interno, abre la clásica.
    Pantalla = None
    if "--clasica" not in sys.argv:
        try:
            if "--consola" in sys.argv:
                from mixmaster.ui.consola_web import ConsolaWeb as Pantalla
            else:
                from mixmaster.ui.estudio_web import EstudioWeb as Pantalla
        except ImportError:
            log.exception("Sin Qt WebEngine: se abre la ventana clásica")
    if Pantalla:
        ventana = Pantalla(settings)
        if settings.get("primera_ejecucion", True):
            ejecutar_primera_configuracion(ventana.clasica, settings)
        ventana.showMaximized()
        _traer_al_frente(ventana)
        log.info("MixMaster iniciado (%s)", Pantalla.__name__)
        return app.exec()
    # </herramientas>

    ventana = MainWindow(settings)

    if settings.get("primera_ejecucion", True):
        ejecutar_primera_configuracion(ventana, settings)
        ventana._refrescar_estado()

    ventana.show()
    log.info("MixMaster iniciado")
    return app.exec()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        log.exception("Error fatal al iniciar MixMaster")
        raise
