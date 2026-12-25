"""Suma de stems: balance intacto, formatos, stems viejos y nombres (25/12/2026). Audio sintético.

Uso:  .venv\\Scripts\\python tests\\test_stems_suma.py
"""

import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mixmaster.automezcla import clasificar_rol, listar_stems  # noqa: E402
from mixmaster.processing import _es_percusion, sumar_stems  # noqa: E402
from mixmaster.stems import CONFIG_DEFAULT, detectar_tipo, procesar_stems  # noqa: E402

SR = 48000
fallos = []


def check(nombre, ok, detalle=""):
    print(f"[{'OK ' if ok else 'FAIL'}] {nombre} — {detalle}")
    if not ok:
        fallos.append(nombre)


def escribir(ruta, x, sr=SR):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(ruta), np.stack([x, x], axis=1), sr)


tmp = Path(tempfile.mkdtemp(prefix="stems_suma_"))
p = SimpleNamespace(dir_stems=tmp / "stems", dir_stems_niveladas=tmp / "niv", dir_analisis=tmp / "an")
t = np.arange(SR * 3) / SR
bombo = 0.8 * np.sin(2 * np.pi * 60 * t) * np.exp(-(t % 0.5) / 0.1)
shaker = 0.02 * np.random.default_rng(0).standard_normal(len(t))

escribir(p.dir_stems / "Kick.flac", bombo)
escribir(p.dir_stems / "Shaker.mp3", shaker)
escribir(p.dir_stems / "Click 90bpm.wav", bombo)
escribir(p.dir_stems / "Mezcla 90bpm.wav", bombo)
escribir(p.dir_stems_niveladas / "Viejo.wav", bombo)
rep = procesar_stems(p)
salidas = sorted(f.name for f in p.dir_stems_niveladas.iterdir())
check("FLAC y MP3 entran; click, mezcla y stems viejos no", salidas == ["Kick.wav", "Shaker.wav"], str(salidas))
check("sin errores", not rep["errores"], str(rep["errores"]))
rms = {f.stem: sf.read(str(f))[0].std() for f in p.dir_stems_niveladas.iterdir()}
antes, despues = (20 * np.log10(v) for v in (shaker.std() / bombo.std(), rms["Shaker"] / rms["Kick"]))
check("el balance entre stems no cambia", abs(antes - despues) < 1.5, f"{antes:.1f} -> {despues:.1f} dB")

mixto = tmp / "mixto"
escribir(mixto / "Bajo.wav", bombo)
escribir(mixto / "Gtr.wav", bombo[: SR * 2], 44100)
mezcla, sr = sumar_stems(mixto)
check("stems a 44.1 y 48 kHz se suman", sr == 48000 and np.isfinite(mezcla).all(), f"{sr} Hz")
check("listar_stems", len(listar_stems(mixto)) == 2)

for nombre, rol in {"vocals": "voz_principal", "Voz": "voz_principal", "drums": "bateria", "OHL": "overhead",
                    "TOM1": "toms", "John guitar": "guitarra", "Overdub Gtr": "guitarra",
                    "Baritone Gtr": "guitarra", "WhatsApp Audio": "generico"}.items():
    check(f"rol de «{nombre}»", clasificar_rol(nombre) == rol, clasificar_rol(nombre))
check("WhatsApp no recibe pasa-altos", detectar_tipo("WhatsApp Audio.wav", CONFIG_DEFAULT)[1] == 0)
check("John guitar no es percusión", not _es_percusion("John guitar.wav") and _es_percusion("OH_drums.wav"))

print(f"RESULTADO: {'todos los checks pasaron' if not fallos else f'{len(fallos)} fallo(s): {fallos}'}")
sys.exit(1 if fallos else 0)
