"""Rutas base de la aplicación (config, logs) y utilidades de disco."""

from pathlib import Path

# Raíz de la app = carpeta que contiene main.py (MixMaster/)
APP_ROOT = Path(__file__).resolve().parent.parent

CONFIG_DIR = APP_ROOT / "config"
LOGS_DIR = APP_ROOT / "logs"

SETTINGS_FILE = CONFIG_DIR / "settings.json"
PERFIL_FILE = CONFIG_DIR / "perfil_bruno.md"  # perfil antiguo (v0.1), se conserva
PERFILES_DIR = CONFIG_DIR / "perfiles"        # perfiles de usuario (v0.1.1)
GENEROS_DIR = CONFIG_DIR / "generos"          # presets de género (v0.1.1)
REFERENCIAS_DIR = GENEROS_DIR / "referencias"  # v0.5: MISMO árbol que la biblioteca por género (etiqueta = carpeta)
HISTORIAL_REFERENCIAS_JSON = CONFIG_DIR / "historial_referencias.json"  # NUEVA v0.5
HISTORIAL_APRENDIZAJE_JSON = CONFIG_DIR / "historial_aprendizaje.json"  # NUEVA v0.5
LOG_FILE = LOGS_DIR / "app.log"


def ensure_app_dirs() -> None:
    """Crea las carpetas config/, perfiles/, generos/, referencias/ y logs/ si no existen."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    PERFILES_DIR.mkdir(parents=True, exist_ok=True)
    GENEROS_DIR.mkdir(parents=True, exist_ok=True)
    REFERENCIAS_DIR.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)


def guardar_json(ruta: Path, datos) -> None:
    """Escribe el JSON en un temporal y lo cambia al final: un corte no lo deja a medias."""
    import json
    import os
    tmp = Path(f"{ruta}.tmp")
    tmp.write_text(json.dumps(datos, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, ruta)
