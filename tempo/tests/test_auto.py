"""Botón A TEMPO (--auto) con batería sintética: BPM, stem corto, final después de la batería.

Uso:  .venv\\Scripts\\python tempo\\tests\\test_auto.py
"""

import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import stems_fix as F  # noqa: E402

SR = F.SR
fallos = []


def check(nombre, ok, detalle=""):
    print(f"[{'OK ' if ok else 'FAIL'}] {nombre} — {detalle}")
    if not ok:
        fallos.append(nombre)


def bateria(bpm, dur, inicio=1.0):
    """Bombo y caja alternados, platillo en corcheas, ±4 ms de baterista."""
    rng = np.random.default_rng(1)
    n, T = int(dur * SR), 60 / bpm
    y = np.zeros(n + SR)

    def golpe(f, d, k, ruido):
        t = np.arange(int(d * SR)) / SR
        return np.sin(2 * np.pi * f * t) * np.exp(-t / k) + ruido * rng.standard_normal(len(t)) * np.exp(-t / (k / 2))
    bombo, caja, plato = golpe(58, .25, .06, .05), golpe(200, .2, .05, .9), .25 * golpe(6000, .05, .012, 1)
    for k in range(int((dur - 1 - inicio) / T)):
        for x, t in ((.5 * (caja if k % 2 else bombo), k * T), (plato, k * T), (plato, (k + .5) * T)):
            i = max(0, int((inicio + t + rng.normal(0, .004)) * SR))
            y[i:i + len(x)] += x
    return np.stack([y[:n]] * 2, axis=1).astype(np.float32)


for bpm, dur in ((72, 45), (90, 45), (128, 45), (90.12, 150)):
    fijo, medido = F.tempo_fijo(bateria(bpm, dur))
    check(f"BPM de un tema a {bpm}", fijo and abs(medido - bpm) < 0.03, f"{medido:g}")

tmp = Path(tempfile.mkdtemp(prefix="tempo_auto_"))
tema = tmp / "tema"
tema.mkdir()
a, b = bateria(76, 20), bateria(110, 45, inicio=3.0)
drums = np.concatenate([a, b])
tono = 0.2 * np.sin(2 * np.pi * 110 * np.arange(len(drums) + 6 * SR) / SR)
sf.write(str(tema / "drums.wav"), drums, SR, subtype="PCM_24")
sf.write(str(tema / "Guitarra electrica.wav"), tono, SR, subtype="PCM_24")   # sigue 6 s más
sf.write(str(tema / "Intro FX.wav"), tono[:8 * SR], SR, subtype="PCM_24")     # termina antes
sf.write(str(tema / "Click Track.wav"), tono, SR, subtype="PCM_24")           # no es música
sal = tmp / "salida"
r = subprocess.run([sys.executable, str(Path(F.__file__)), str(tema), str(sal), "0", "--auto"],
                   capture_output=True, text=True, encoding="utf-8", errors="replace")
check("tema en dos tempos: termina", r.returncode == 0, r.stdout[-300:] + r.stderr[-300:] if r.returncode else "")
nombres = sorted(p.name for p in sal.glob("*.flac"))
guit = [n for n in nombres if n.startswith("Guitarra electrica parte 2 ")]
check("nombres enteros y con BPM", len(guit) == 1 and len(nombres) == 9, str(nombres))
if guit:
    largo = sf.info(str(sal / guit[0])).duration
    check("el final después de la batería no se corta", largo > 50, f"{largo:.1f} s")

print(f"RESULTADO: {'todos los checks pasaron' if not fallos else f'{len(fallos)} fallo(s): {fallos}'}")
sys.exit(1 if fallos else 0)
