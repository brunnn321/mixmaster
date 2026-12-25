"""Procesamiento de primera pasada de stems (v0.3 adelantada).

- Gain staging: la MISMA ganancia para todos los stems, con el pico más alto a
  -6 dBFS. Nivelar cada uno por su lado rompía el balance de la mezcla: un shaker
  quedaba tan fuerte como el bombo (25/12/2026).
- Highpass conservador (12 dB/oct) según tipo de pista detectado por nombre.

Los originales de 02_stems/ NUNCA se tocan: todo se escribe en
05_mezclas_revision/stems_niveladas/. El mapeo nombre→tipo y las frecuencias
viven en config/stems.json (editable).
"""

import json
from datetime import datetime
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal

from .app_paths import CONFIG_DIR
from .audio_analysis import cargar_audio, db
from .automezcla import contiene_clave, listar_stems
from .logger import get_logger
from .project import Project

log = get_logger("mixmaster.stems")

STEMS_CONFIG_FILE = CONFIG_DIR / "stems.json"

# Config por defecto: primera regla que matchea gana (bajo/kick va primero
# para que "kick" nunca reciba highpass aunque el nombre contenga otra clave)
CONFIG_DEFAULT = {
    "pico_objetivo_dbfs": -6.0,
    "orden_filtro": 2,
    "tipos": [
        {"tipo": "bajo/kick", "claves": ["bass", "bajo", "kick", "bombo", "sub"],
         "highpass_hz": 0},
        {"tipo": "guitarra", "claves": ["gtr", "guitar", "guitarra"],
         "highpass_hz": 80},
        {"tipo": "voz", "claves": ["vox", "voz", "voice", "vocal"],
         "highpass_hz": 90},
        {"tipo": "platos/OH", "claves": ["oh", "overhead", "platos", "cymbal",
                                          "crash", "ride", "hihat", "hat"],
         "highpass_hz": 150},
    ],
}


def cargar_config_stems() -> dict:
    """Lee config/stems.json; lo crea con defaults si no existe."""
    if not STEMS_CONFIG_FILE.exists():
        try:
            STEMS_CONFIG_FILE.write_text(
                json.dumps(CONFIG_DEFAULT, indent=2, ensure_ascii=False), encoding="utf-8")
            log.info("Config de stems creada: %s", STEMS_CONFIG_FILE)
        except Exception:
            log.exception("No se pudo crear stems.json; se usan defaults")
        return dict(CONFIG_DEFAULT)
    try:
        cfg = json.loads(STEMS_CONFIG_FILE.read_text(encoding="utf-8"))
        # Completa claves faltantes con defaults
        for k, v in CONFIG_DEFAULT.items():
            cfg.setdefault(k, v)
        return cfg
    except Exception:
        log.exception("stems.json ilegible; se usan defaults")
        return dict(CONFIG_DEFAULT)


def detectar_tipo(nombre: str, cfg: dict) -> tuple[str, float]:
    """Devuelve (tipo, highpass_hz) según el nombre del archivo.

    Primera regla cuyo alguna clave aparezca en el nombre (minúsculas) gana;
    sin match → sin filtro.
    """
    nombre = Path(nombre).stem
    for regla in cfg.get("tipos", []):
        if any(contiene_clave(nombre, clave) for clave in regla.get("claves", [])):
            return regla.get("tipo", "?"), float(regla.get("highpass_hz", 0))
    return "otro", 0.0


def _filtrar_stem(path: Path, cfg: dict) -> tuple:
    """(audio con el highpass de su tipo, sr, tipo, highpass_hz, audio de entrada)."""
    entrada, sr = cargar_audio(path)
    tipo, hp_hz = detectar_tipo(path.name, cfg)
    if hp_hz <= 0:
        return entrada, sr, tipo, hp_hz, entrada
    # Highpass conservador (orden 2 = 12 dB/oct)
    sos = signal.butter(int(cfg.get("orden_filtro", 2)), hp_hz / (sr / 2),
                        btype="highpass", output="sos")
    return signal.sosfilt(sos, entrada, axis=0), sr, tipo, hp_hz, entrada


def _procesar_stem(path: Path, destino: Path, cfg: dict, ganancia: float) -> dict:
    """Escribe el stem filtrado con la ganancia común. Devuelve reporte."""
    audio, sr, tipo, hp_hz, entrada = _filtrar_stem(path, cfg)
    audio = audio * ganancia
    sf.write(str(destino), audio, sr, subtype="PCM_24")
    return {
        "archivo": path.name,
        "tipo": tipo,
        "highpass_hz": hp_hz,
        "pico_in_db": round(db(float(np.max(np.abs(entrada)))), 1),
        "rms_in_db": round(db(float(np.sqrt(np.mean(entrada ** 2)))), 1),
        "ganancia_db": round(20 * float(np.log10(ganancia)), 1),
        "pico_out_db": round(db(float(np.max(np.abs(audio)))), 1),
        "salida": destino.name,
    }


def reporte_stems_legible(reporte: dict) -> str:
    """Convierte el reporte de procesamiento en texto legible."""
    lineas = [
        "══ GAIN STAGING + HIGHPASS DE STEMS ══",
        f"Fecha: {reporte['fecha']}   Stems procesados: {len(reporte['stems'])}",
        f"Pico del stem más fuerte: {reporte['pico_objetivo_dbfs']} dBFS   Filtro: {reporte['orden_filtro'] * 6} dB/oct",
        f"Salida: {reporte['carpeta_salida']}",
        "",
    ]
    for s in reporte["stems"]:
        hp = f"HP {s['highpass_hz']:g} Hz" if s["highpass_hz"] > 0 else "sin filtro"
        lineas.append(
            f"  {s['archivo']:<28} [{s['tipo']:<10}] {hp:<12} "
            f"pico {s['pico_in_db']:>6} → {s['pico_out_db']:>6} dB  "
            f"(ganancia {s['ganancia_db']:+.1f} dB)"
        )
    if reporte.get("errores"):
        lineas += ["", "— ERRORES —"]
        for e in reporte["errores"]:
            lineas.append(f"  ⚠ {e}")
    if not reporte["stems"] and not reporte.get("errores"):
        lineas.append("  (no se encontraron stems en 02_stems/)")
    return "\n".join(lineas)


def procesar_stems(proyecto: Project, progreso=None) -> dict:
    """Procesa todos los stems de 02_stems/ del proyecto. Devuelve reporte.

    Escribe las copias en 05_mezclas_revision/stems_niveladas/ y el reporte
    legible en 04_analisis/gain_staging.txt. Los originales no se modifican.
    """
    def avisar(msg):
        log.info(msg)
        if progreso:
            progreso(msg)

    cfg = cargar_config_stems()
    dir_stems = proyecto.dir_stems
    dir_salida = proyecto.dir_stems_niveladas
    dir_salida.mkdir(parents=True, exist_ok=True)

    archivos = listar_stems(dir_stems)

    reporte = {
        "fecha": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "pico_objetivo_dbfs": cfg.get("pico_objetivo_dbfs", -6.0),
        "orden_filtro": int(cfg.get("orden_filtro", 2)),
        "carpeta_salida": str(dir_salida),
        "stems": [],
        "errores": [],
    }

    for viejo in dir_salida.glob("*.*"):   # copias generadas antes: si quedan, se suman a la mezcla nueva
        if viejo.is_file():
            viejo.unlink()

    # Primera pasada: el pico más alto de todos fija una sola ganancia
    picos = {}
    for i, path in enumerate(archivos, 1):
        avisar(f"Midiendo stem {i}/{len(archivos)}: {path.name}…")
        try:
            picos[path] = float(np.max(np.abs(_filtrar_stem(path, cfg)[0])))
        except Exception as e:
            log.exception("No se pudo leer el stem %s", path.name)
            reporte["errores"].append(f"{path.name}: {e}")
    pico = max(picos.values(), default=0.0)
    ganancia = 10 ** (float(cfg.get("pico_objetivo_dbfs", -6.0)) / 20) / pico if pico > 1e-9 else 1.0

    repetidos = [p.stem.lower() for p in picos]
    for i, path in enumerate(picos, 1):
        avisar(f"Procesando stem {i}/{len(picos)}: {path.name}…")
        # siempre .wav: es lo que busca la app para habilitar MASTER
        base = path.stem if repetidos.count(path.stem.lower()) == 1 else path.name.replace(".", " ")
        try:
            reporte["stems"].append(_procesar_stem(path, dir_salida / f"{base}.wav", cfg, ganancia))
        except Exception as e:
            log.exception("Fallo procesando stem %s", path.name)
            reporte["errores"].append(f"{path.name}: {e}")

    texto = reporte_stems_legible(reporte)
    try:
        proyecto.dir_analisis.mkdir(parents=True, exist_ok=True)  # on-demand
        (proyecto.dir_analisis / "gain_staging.txt").write_text(texto, encoding="utf-8")
    except Exception:
        log.exception("No se pudo escribir gain_staging.txt")

    avisar(f"Stems listos: {len(reporte['stems'])} procesados, "
           f"{len(reporte['errores'])} errores.")
    return reporte
