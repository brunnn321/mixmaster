"""Tempo Genius: un solo botón. Se sube la carpeta de stems (o se arrastra) y la app hace todo sola.

Bruno, 15/12/2026: "solo quiero subir y directo haga el trabajo". Llama a tempo/stems_fix.py con --auto
(decide el BPM, el compás y si solo hay que asentar el pulso o enderezar el tema). Al terminar abre la
carpeta con el resultado marcado.
"""

import sys
from pathlib import Path

from PySide6.QtCore import QProcess, QProcessEnvironment, Qt
from PySide6.QtWidgets import QDialog, QFileDialog, QLabel, QPushButton, QVBoxLayout

from ..logger import get_logger

log = get_logger("mixmaster.ui.tempo")

SCRIPT = Path(__file__).resolve().parents[2] / "tempo" / "stems_fix.py"
ESTILO_BOTON = (
    "QPushButton { font-weight: 800; font-size: 28px; letter-spacing: 4px; color: white;"
    " border-radius: 14px; border: 1px solid #4fa76a;"
    " background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #4aa06a, stop:1 #2c6b46); }"
    " QPushButton:hover { background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #55b478, stop:1 #337a50); }"
    " QPushButton:pressed { background: #2a5f3e; }"
    " QPushButton:disabled { background: #2a3b31; color: #6f8579; border-color: #33463b; }")


class TempoDialog(QDialog):
    """Un botón: A TEMPO. Clic o arrastrar la carpeta de stems encima."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("⏱ Tempo Genius")
        self.resize(520, 260)
        self.setAcceptDrops(True)
        self._proc = None
        self._cola = []
        self._actual = None
        self._ultima = ""

        lay = QVBoxLayout(self)
        self.btn = QPushButton("A TEMPO")
        self.btn.setCursor(Qt.PointingHandCursor)
        self.btn.setMinimumHeight(150)
        self.btn.setStyleSheet(ESTILO_BOTON)
        self.btn.clicked.connect(self._elegir)
        lay.addWidget(self.btn)
        self.lbl = QLabel("Clic o arrastra aquí la carpeta de stems.")
        self.lbl.setWordWrap(True)
        self.lbl.setStyleSheet("color: #7fd99a; font-weight: bold;")
        lay.addWidget(self.lbl)

    def _elegir(self):
        carpeta = QFileDialog.getExistingDirectory(self, "Carpeta de stems")
        if carpeta:
            self._agregar([Path(carpeta)])

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and any(u.isLocalFile() for u in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        self._agregar([Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()])

    def _agregar(self, rutas):
        carpetas = [r for r in rutas if r.is_dir()]
        if not carpetas:
            self.lbl.setText("Eso es un archivo suelto: arrastra la carpeta que tiene los stems.")
            return
        self._cola += carpetas
        if self._proc is None:
            self._siguiente()

    @staticmethod
    def _salida(ruta: Path) -> Path:
        destino, v = ruta.parent / "A TEMPO" / ruta.name, 2
        while destino.exists():            # nunca se pisa un resultado anterior
            destino = ruta.parent / "A TEMPO" / f"{ruta.name} V{v}"
            v += 1
        return destino

    def _siguiente(self):
        if not self._cola:
            self.btn.setEnabled(True)
            return
        ruta = self._cola.pop(0)
        self._actual = self._salida(ruta)
        self.btn.setEnabled(False)
        self.lbl.setText(f"Trabajando en {ruta.name}…")
        self._proc = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONIOENCODING", "utf-8")
        self._proc.setProcessEnvironment(env)
        self._proc.setProcessChannelMode(QProcess.MergedChannels)
        self._proc.readyReadStandardOutput.connect(self._leer)
        self._proc.finished.connect(self._terminado)
        self._proc.start(sys.executable, ["-u", str(SCRIPT), str(ruta), str(self._actual), "0", "--auto"])

    def _leer(self):
        texto = bytes(self._proc.readAllStandardOutput()).decode("utf-8", errors="replace").strip()
        if texto:
            self._ultima = texto.splitlines()[-1]

    def _terminado(self, codigo, _estado):
        self._proc = None
        if codigo == 0 and self._actual.exists():
            self.lbl.setText(f"✓ Listo: {self._actual}")
            try:
                from .abrir import mostrar_en_carpeta
                marcado = next(self._actual.glob("Batería *bpm.flac"), None) or next(self._actual.glob("Mezcla *bpm.flac"))
                mostrar_en_carpeta(marcado)
            except Exception:
                log.exception("No se pudo abrir la carpeta de salida")
        else:
            self.lbl.setText(f"✗ Falló: {self._ultima}")
        self._siguiente()

    def closeEvent(self, event):
        self._cola.clear()   # al cortar el actual, no arrancar el siguiente con la ventana cerrada
        if self._proc and self._proc.state() != QProcess.NotRunning:
            self._proc.kill()
            self._proc.waitForFinished(2000)
        super().closeEvent(event)
