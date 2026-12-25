"""Pantalla principal: todo en una sola vista (ui/web/estudio.html).

Aprobada por Bruno sobre la maqueta del 25/12/2026. Usa el motor de siempre: la
ventana clásica vive oculta (consola_web.py) y sigue abriendo proyectos, stems y
herramientas. Python manda el estado completo a la página cada vez que cambia.
"""

import json
import re
from pathlib import Path

from PySide6.QtCore import QEvent, QTemporaryDir, QThread, QTimer, QUrl, Signal, Slot
from PySide6.QtWebEngineCore import QWebEngineSettings
from PySide6.QtWidgets import QFileDialog

from ..app_paths import REFERENCIAS_DIR
from ..learning import borrar_voto, registrar_aprobado, registrar_rechazado
from ..logger import get_logger
from ..profiles import leer_arbol, listar_generos
from ..project import abrir_proyecto
from .consola_web import FORMATOS, ConsolaWeb, Puente
from .main_window import MasterWorker, _es_audio, config_cadena

log = get_logger("mixmaster.ui.estudio")

# lo que el aprendizaje y la pantalla necesitan de un master: se guarda en el proyecto
CLAVES_RESUMEN = ("wav", "target_lufs", "lufs_final", "crest_final", "true_peak_final",
                  "eq_aplicado_db", "ajuste_ancho_db", "multibanda_db", "mono_bass_hz",
                  "score", "referencias", "etapas", "revision", "genero")
CADENAS = {"limpio": "Limpia", "cadenaV3": "V3"}


class PuenteEstudio(Puente):
    @Slot()
    def cargar(self):
        self.c.cargar()

    @Slot(str)
    def poner(self, datos):
        self.c.poner(json.loads(datos))

    @Slot()
    def master(self):
        self.c.master()

    @Slot()
    def cancelar(self):
        self.c.cancelar()

    @Slot(str, int)
    def votarVersion(self, ruta, voto):
        self.c.votar_version(ruta, voto)

    @Slot(int, str, str)
    def pedirAudio(self, i, clave, ruta):
        self.c.pedir_audio(i, clave, ruta)

    @Slot(str)
    def mostrarArchivo(self, ruta):
        from .abrir import mostrar_en_carpeta
        mostrar_en_carpeta(ruta)


class AudioWorker(QThread):
    """Prepara un archivo para la pantalla: copia interna WAV de 16 bits (el
    navegador no abre todos los formatos), onda, espectro y mediciones."""

    listo = Signal(int, str, dict)

    def __init__(self, i, clave, ruta, copia):
        super().__init__()
        self.i, self.clave, self.ruta, self.copia = i, clave, ruta, copia

    def run(self):
        try:
            import numpy as np
            import soundfile as sf
            from ..audio_analysis import (cargar_audio, crest_factor_db, espectro_suavizado,
                                          lufs_integrado, true_peak_db)
            audio, sr = cargar_audio(Path(self.ruta))
            if audio.shape[1] == 1:
                audio = np.repeat(audio, 2, axis=1)
            sf.write(self.copia, np.clip(audio, -1, 1), sr, subtype="PCM_16")
            cortes = np.linspace(0, len(audio), 1201).astype(int)[:-1]
            onda = np.maximum.reduceat(np.abs(audio).max(axis=1), cortes)
            f, db = espectro_suavizado(audio, sr, 120)
            lufs = lufs_integrado(audio, sr)
            d = {"lufs": float(lufs) if np.isfinite(lufs) else -70.0,
                 "pico": float(true_peak_db(audio, sr)), "crest": float(crest_factor_db(audio)),
                 "dur": len(audio) / sr, "onda": [round(float(v), 4) for v in onda],
                 "f": [round(float(v), 1) for v in f], "db": [round(float(v), 1) for v in db],
                 "url": QUrl.fromLocalFile(self.copia).toString()}
        except Exception as e:
            log.exception("No se pudo preparar %s", self.ruta)
            d = {"error": f"No se pudo leer {Path(self.ruta).name}: {e}"}
        self.listo.emit(self.i, self.clave, d)


def etiqueta_version(nombre: str) -> dict:
    """'master_v02R1_tema_-9LUFS_limpio_2.wav' → {'n': 'v02R1 (2)', 'd': '−9 · Limpia'}."""
    m = re.match(r"master_(v\d+(?:r\d+)?)_.*_(-?[\d.]+)LUFS(?:_(limpio|cadenaV3))?(?:_(\d+))?$",
                 Path(nombre).stem, re.I)
    if not m:
        return {"n": Path(nombre).stem, "d": "Voz" if "_voz" in nombre else ""}
    return {"n": m[1] + (f" ({m[4]})" if m[4] else ""),
            "d": f"{m[2].replace('-', '−').replace('.', ',')} · {CADENAS.get(m[3], 'Completa')}"}


class EstudioWeb(ConsolaWeb):
    HTML = Path(__file__).parent / "web" / "estudio.html"
    PUENTE = PuenteEstudio

    def __init__(self, settings):
        super().__init__(settings)
        self.setWindowTitle("MixMaster")
        # sin esto el sonido queda trabado hasta el primer clic
        self.vista.settings().setAttribute(QWebEngineSettings.PlaybackRequiresUserGesture, False)
        self._tmp = QTemporaryDir()
        self._cola: dict[int, tuple] = {}      # lugar (0 mezcla, 1 master, 2 referencia) -> pedido
        self._audios: dict[str, dict] = {}     # clave -> datos ya preparados
        self._audio = None
        self._n_copia = 0
        self._parecidas_de = None
        self._lista_parecidas: list | None = []
        self._cerrando = False
        self._firma = None
        self.clasica.installEventFilter(self)
        # el navegador abriría lo soltado como página: lo recibe la ventana
        self.vista.setAcceptDrops(False)
        self.setAcceptDrops(True)
        ultimo = Path(settings.get("ultimo_proyecto") or "")
        if settings.get("ultimo_proyecto") and ultimo.is_dir():
            try:
                self.clasica._set_proyecto(abrir_proyecto(ultimo))
            except Exception:
                log.exception("No se pudo reabrir el último proyecto")
        # la clásica (stems, DAW, sus diálogos) también cambia cosas: se mira cada segundo
        self._reloj = QTimer(self, interval=1000, timeout=self._mirar)

    # ------------------------------------------------------------ estado

    def enviar_inicio(self):
        self._reloj.start()
        self._mirar(forzar=True)

    @property
    def trabajando(self) -> bool:
        return bool(self._worker and self._worker.isRunning())

    def _carpeta_niveladas(self) -> Path | None:
        p = self.clasica.proyecto
        d = p.dir_stems_niveladas if p else None
        return d if d and d.is_dir() and any(d.glob("*.wav")) else None

    def _versiones(self) -> list[Path]:
        p = self.clasica.proyecto
        if not p:
            return []
        voces = p.dir_entregables.glob("*_voz*.wav") if p.dir_entregables.is_dir() else ()
        return sorted({*p.listar_masters(), *voces}, key=lambda a: a.stat().st_mtime, reverse=True)

    @staticmethod
    def _archivo(ruta) -> dict | None:
        """{ruta, nombre, clave}: la clave cambia si se vuelve a exportar encima."""
        ruta = Path(ruta)
        if not ruta.is_file():
            return None
        return {"ruta": str(ruta), "nombre": ruta.name, "clave": f"{ruta}|{ruta.stat().st_mtime_ns}"}

    def _mirar(self, forzar=False):
        c = self.clasica
        if c.proyecto and c.proyecto.root != getattr(self, "_root", None):
            self._root = c.proyecto.root
            g = c.proyecto.leer_config().get("genero")
            if g in listar_generos():
                self.settings.set("genero_activo", g)
        mezcla = self._archivo(c.wav_activo) if c.wav_activo else None
        firma = (str(c.proyecto and c.proyecto.root), mezcla and mezcla["clave"],
                 str(self._carpeta_niveladas()), str(c.referencia), c._modo_audio,
                 tuple(map(str, self._versiones())), self.genero,
                 c.ocupado, self.trabajando)
        if firma != self._firma or forzar:
            self._firma = firma
            self._buscar_si_cambio(mezcla)
            self.enviar_estado(mezcla)

    def enviar_estado(self, mezcla=None):
        from ..loudness_targets import TARGETS_PLATAFORMA
        c = self.clasica
        cfg = c.proyecto.leer_config() if c.proyecto else {}
        if mezcla is None and c.wav_activo:
            mezcla = self._archivo(c.wav_activo)
        niveladas = None if mezcla else self._carpeta_niveladas()
        ref = self._archivo(c.referencia[0]) if c.referencia else None
        guardadas = cfg.get("versiones", {})
        propio = self._target_default()
        arbol = leer_arbol()
        self.js("estado", {
            "proyecto": c.proyecto.nombre if c.proyecto else "",
            "raiz": str(c.proyecto.root) if c.proyecto else "",
            "mezcla": mezcla,
            "stems": len(list(niveladas.glob("*.wav"))) if niveladas else 0,
            "voz": c._modo_voz(), "ref": ref,
            "parecidas": self._lista_parecidas,
            "versiones": [{**self._archivo(v), **etiqueta_version(v.name),
                           "voto": guardadas.get(v.name, {}).get("voto", 0),
                           "votable": v.name in guardadas,
                           "genero": (guardadas.get(v.name, {}).get("resumen") or {}).get("genero"),
                           "revision": (guardadas.get(v.name, {}).get("resumen") or {}).get("revision") or {}}
                          for v in self._versiones()],
            "generos": [{"id": g, "nombre": (arbol.get(g) or {}).get("nombre")
                         or g.replace("_", " ").capitalize()} for g in listar_generos()],
            "destinos": [{"id": "propio", "nombre": f"Tu volumen, {propio:g} LUFS"},
                         {"id": "auto", "nombre": "Automático, según la dinámica"}]
                        + [{"id": n, "nombre": f"{re.sub(r' *[(].*[)]$', '', n)}, {d['lufs']:g} LUFS"}
                           for n, d in TARGETS_PLATAFORMA.items()],
            "gen": self.genero, "cad": self.settings.get("cadena") or "completa",
            "dest": (cfg.get("estudio") or {}).get("dest", "propio"),
            "k": (cfg.get("estudio") or {}).get("k"),
            "ocupado": c.ocupado and not self.trabajando, "master": self.trabajando})

    def poner(self, d: dict):
        """La página cambió algo (perillas, referencia, destino, cadena o género): se guarda."""
        c = self.clasica
        ref = [Path(d["ref"])] if d.get("ref") else None
        if ref != (c.referencia or None):
            c.referencia = ref
            c._refrescar_referencias()      # también la deja anotada en el proyecto
        self.settings.set("cadena", d["cad"])
        otro_genero = d["gen"] != self.genero
        if otro_genero and d["gen"] in listar_generos():
            self.settings.set("genero_activo", d["gen"])
        if c.proyecto:
            if otro_genero:
                c.proyecto.set_config("genero", d["gen"])
            c.proyecto.set_config("estudio", {"k": d["k"], "dest": d["dest"]})
        self._mirar()

    # ------------------------------------------------------------ fuente y referencia

    def cargar(self):
        rutas, _ = QFileDialog.getOpenFileNames(
            self, "Una canción, o todos sus stems juntos", "", FORMATOS)
        self._cargar_rutas(rutas)

    def _cargar_rutas(self, rutas: list[str]):
        if not rutas or self.trabajando or self.clasica.ocupado:
            return
        if len(rutas) == 1:
            self.clasica._cargar_audio_desde_path(rutas[0])
        else:
            self.clasica._cargar_stems_desde_paths(rutas)
            if self.clasica.proyecto:       # con stems no manda la mezcla que tuviera el proyecto
                self.clasica.wav_activo = None
                self.clasica.proyecto.set_config("mezcla", "")
        self._mirar()

    def dragEnterEvent(self, e):
        if any(_es_audio(u.toLocalFile()) for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        rutas = [u.toLocalFile() for u in e.mimeData().urls() if _es_audio(u.toLocalFile())]
        QTimer.singleShot(0, lambda: self._cargar_rutas(rutas))   # fuera del arrastre: abre diálogos

    def elegir_referencia(self):
        if not self.clasica.proyecto:
            self.js("aviso", "Primero carga una canción o sus stems.")
            return
        ruta, _ = QFileDialog.getOpenFileName(self, "Elegir referencia", str(REFERENCIAS_DIR), FORMATOS)
        if ruta:
            self.clasica.referencia = [Path(ruta)]
            self.clasica._refrescar_referencias()
            self._mirar()

    def _buscar_si_cambio(self, mezcla):
        clave = mezcla["clave"] if mezcla and not self.clasica._modo_voz() else None
        if clave == self._parecidas_de:
            return
        if self._parecidas and self._parecidas.isRunning():
            return      # al terminar la anterior se vuelve a mirar
        self._parecidas_de = clave
        self._lista_parecidas = None if clave else []
        if clave:
            self._buscar_parecidas(Path(mezcla["ruta"]))
            self._parecidas.finished.connect(lambda: self._mirar(forzar=True))

    def _parecidas_listas(self, wav: str, lista: list):
        if self.clasica.wav_activo and str(self.clasica.wav_activo) == wav:
            self._lista_parecidas = [
                {**a, "distancia": x["distancia_db"]} for x in lista if (a := self._archivo(x["ruta"]))]

    # ------------------------------------------------------------ audio para la página

    def pedir_audio(self, i: int, clave: str, ruta: str):
        if clave in self._audios:
            self.js("audio", i, clave, self._audios[clave])
            return
        self._cola[i] = (clave, ruta)
        self._siguiente_audio()

    def _siguiente_audio(self):
        if not self._cola or (self._audio and self._audio.isRunning()):
            return
        i = next(iter(self._cola))
        clave, ruta = self._cola.pop(i)
        self._n_copia += 1
        self._audio = AudioWorker(i, clave, ruta, self._tmp.filePath(f"{self._n_copia}.wav"))
        self._audio.setParent(self)
        self._audio.listo.connect(self._audio_listo)
        self._audio.finished.connect(self._siguiente_audio)
        self._audio.start()

    def _audio_listo(self, i: int, clave: str, d: dict):
        if "error" not in d:
            self._audios[clave] = d
            while len(self._audios) > 8:    # las copias viejas se borran del disco
                vieja = self._audios.pop(next(iter(self._audios)))
                Path(QUrl(vieja["url"]).toLocalFile()).unlink(missing_ok=True)
        self.js("audio", i, clave, d)

    # ------------------------------------------------------------ master

    def master(self):
        from ..loudness_targets import TARGETS_PLATAFORMA
        c = self.clasica
        if self.trabajando or c.ocupado or not c.proyecto:
            return
        if c._modo_voz():
            c._procesar_voz()
            return
        stems = None if c.wav_activo else self._carpeta_niveladas()
        if not c.wav_activo and not stems:
            self.js("aviso", "Primero carga una canción o sus stems.")
            return
        est = c.proyecto.leer_config().get("estudio") or {}
        dest = est.get("dest", "propio")
        target = (0.0 if dest == "auto" else TARGETS_PLATAFORMA[dest]["lufs"]
                  if dest in TARGETS_PLATAFORMA else self._target_default())
        k = est.get("k") or {}
        rev = {n: k[j] for n, j in (("brillo_db", "brillo"), ("grave_db", "grave"), ("volumen_lu", "vol"))
               if k.get(j)}
        cadena = self.settings.get("cadena") or "completa"
        if k.get("mat", 100) != 100 and cadena != "v3":
            rev["matching"] = k["mat"] / 100
        self._worker = MasterWorker(
            c.wav_activo, c.referencia, float(target), c.proyecto.dir_masters,
            c.proyecto.dir_entregables, self._siguiente_version(), stems, self.genero, rev or None,
            cfg=config_cadena(cadena, self.genero))
        self._worker.proyecto = c.proyecto      # el resultado se anota donde empezó
        self._worker.setParent(self)
        self._worker.progreso.connect(lambda m: self.js("progreso", m))
        self._worker.terminado.connect(self._master_ok)
        self._worker.fallo.connect(self._master_error)
        self._worker.finished.connect(self._master_fin)
        c.trabajando = True
        self._worker.start()
        self._mirar()

    def cancelar(self):
        if self.trabajando:
            self._worker.cancelar = True
            self.js("progreso", "Cancelando: termina la etapa en curso…")

    def _master_ok(self, r: dict):
        p = self._worker.proyecto
        versiones = p.leer_config().get("versiones", {})
        versiones[Path(r["wav"]).name] = {"voto": 0, "resumen": {k: r.get(k) for k in CLAVES_RESUMEN}}
        p.set_config("versiones", versiones)
        avisos = [r[a] for a in ("aviso_crest_fuera_zona", "aviso_referencia_no_calza", "aviso_eq_grande",
                                 "aviso_referencia_calidad", "aviso_codec", "aviso_limitacion") if r.get(a)]
        self.js("aviso", " · ".join(["Master listo", *(r.get("decisiones") or []), *avisos]))

    def _master_error(self, msg: str):
        self.js("aviso", msg if msg.startswith("Cancelado") else f"El master falló: {msg}")

    def _master_fin(self):
        self.clasica.trabajando = False
        if self._cerrando:
            self.close()
        else:
            self._mirar(forzar=True)

    def votar_version(self, ruta: str, voto: int):
        """voto: 0 ninguno, 1 me gusta, 2 no me gusta. Se puede cambiar o quitar."""
        p = self.clasica.proyecto
        versiones = p.leer_config().get("versiones", {})
        v = versiones.get(Path(ruta).name)
        if not v:
            return
        r = v["resumen"]
        borrar_voto(r["wav"])
        if voto:
            (registrar_aprobado if voto == 1 else registrar_rechazado)(r.get("genero") or self.genero, r)
        v["voto"] = voto
        p.set_config("versiones", versiones)
        self._mirar(forzar=True)

    # ------------------------------------------------------------ herramientas y cierre

    def abrir_herramienta(self, nombre: str):
        c = self.clasica
        propias = {"proyecto": c._abrir_proyecto, "carpeta": c._abrir_carpeta, "tempo": c._abrir_tempo,
                   "biblioteca": c._analizar_biblioteca}
        if nombre in propias:
            propias[nombre]()
        else:
            if nombre == "ab":      # el panel de A/B vive dentro de la ventana clásica
                c.showMaximized()
            super().abrir_herramienta(nombre)
        self._mirar(forzar=True)

    def eventFilter(self, obj, e):
        # cerrar la ventana clásica solo la esconde: la app es esta pantalla
        if obj is self.clasica and e.type() == QEvent.Close and self.isVisible():
            self.clasica.hide()
            e.ignore()
            return True
        return super().eventFilter(obj, e)

    def closeEvent(self, e):
        if self.trabajando:         # se corta limpio y se cierra sola al terminar la etapa
            self._cerrando = True
            self.cancelar()
            e.ignore()
            return
        self._reloj.stop()
        self._cola.clear()
        for w in (self._audio, self._parecidas):
            if w and w.isRunning():
                w.wait()
        self.hide()
        super().closeEvent(e)
