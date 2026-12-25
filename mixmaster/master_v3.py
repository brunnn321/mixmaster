"""Master V3: tercera cadena de la app (processing.config_v3). Pocas etapas, cada una con un porqué:

1. Tono: solo se corrige, y poco, lo que se sale de lo normal en los discos medidos de la
   biblioteca. La referencia no manda: es otra canción, y copiarla copia sus instrumentos
   (medido el 25/12/2026 con 172 temas: copiarla al 100 % duplicó el error).
2. Zonas: se miran DESPUÉS del tono, así no se corrige dos veces lo mismo.
3. Compresor 1.5:1 que no escucha el bombo (detector sin graves).
4. Volumen: un solo limitador; redondear golpes quedó apagado porque medido ensucia
   más (25/12/2026). La ganancia se busca siempre desde el audio sin limitar: nunca se limita lo ya limitado.
   Limitador con ventana suave (Berners y Abel: un FIR en el lookahead evita la
   distorsión de los cambios bruscos de ganancia) y soltado doble según el material.
"""

import json
from functools import lru_cache
from pathlib import Path

import numpy as np
from scipy import signal
from scipy.ndimage import minimum_filter1d

from .audio_analysis import espectro_suavizado, lufs_integrado, tramos_fuertes, true_peak_db
from .processing import (BANDAS_HZ, F_MAX_MATCH_HZ, _aplicar_fir, _bandas_vacias, _clipper_transitorios,
                         _curva_fir_fina, _peaking_biquad, declip_ligero)
from .qc import problemas_mezcla


def forma(audio, sr):
    """(freqs, dB) del tono de las partes fuertes, sin el nivel."""
    f, m = espectro_suavizado(tramos_fuertes(audio, sr), sr, 40)   # las bandas de la biblioteca
    f, m = np.asarray(f), np.asarray(m)
    return f, m - np.median(m[f <= F_MAX_MATCH_HZ])


@lru_cache(maxsize=1)
def norma_biblioteca():
    """(media, desvío) del tono de los temas ya analizados, o None si hay menos de 20."""
    ruta = Path(__file__).resolve().parent.parent / "config" / "biblioteca" / "analisis.jsonl"
    temas = {}
    for linea in ruta.read_text(encoding="utf-8").splitlines() if ruta.exists() else ():
        try:
            d = json.loads(linea)
        except json.JSONDecodeError:
            continue
        fino = (d.get("diagnostico") or {}).get("espectro_fino")
        if fino:
            f, m = np.array(fino["freqs"]), np.array(fino["db"], float)
            temas[d["ruta"]] = m - np.median(m[f <= F_MAX_MATCH_HZ])
    temas = [m for m in temas.values() if np.abs(m[f <= F_MAX_MATCH_HZ]).max() < 60]
    return (np.mean(temas, 0), np.std(temas, 0)) if len(temas) >= 20 else None


def curva_tono(mezcla, sr, ref=None, sr_ref=None, norma=None, peso_ref=0.0,
               zona_libre_db=3.0, intensidad=0.3, tope_db=5.0):
    """(freqs, dB): diferencia ancha con el objetivo; lo menor a `zona_libre_db` se deja.

    `peso_ref` = cuánto inclina la referencia, siempre recortada a medio desvío de la norma."""
    f, m = forma(mezcla, sr)
    r = forma(ref, sr_ref)[1] if ref is not None and (peso_ref or norma is None) else norma[0]
    if norma is not None:
        r = norma[0] + peso_ref * np.clip(r - norma[0], -0.5 * norma[1], 0.5 * norma[1])
    util = f <= F_MAX_MATCH_HZ
    d = r - m
    d = d - np.median(d[util])
    d[~util] = d[util][-1]
    # ~1 octava: los picos angostos son notas e instrumentos, no el tono del disco
    d = np.convolve(np.pad(d, 2, mode="edge"), [.1, .24, .32, .24, .1], mode="valid")
    d = np.sign(d) * np.maximum(np.abs(d) - zona_libre_db, 0.0) * intensidad
    vacias = _bandas_vacias(m, util)
    d[vacias] = np.minimum(d[vacias], 0.0)
    d[~util] = np.minimum(d[~util], 0.0)
    return f, np.clip(d, -tope_db, tope_db)


def comprimir(audio, sr, ratio=1.5, ataque_ms=30.0, soltado_ms=200.0, max_db=2.0):
    """Compresor de bus con detector RMS sin graves: el bombo no mueve la mezcla."""
    sos = signal.butter(2, 120, "highpass", fs=sr, output="sos")
    b = 64
    n = -(-len(audio) // b)
    pot = np.pad((signal.sosfilt(sos, audio, axis=0) ** 2).mean(axis=1), (0, n * b - len(audio)))
    db = 10 * np.log10(pot.reshape(n, b).mean(axis=1) + 1e-12)
    a = np.exp(-b / (0.01 * sr))
    db = 10 * np.log10(signal.lfilter([1 - a], [1, -a], 10 ** (db / 10)) + 1e-12)
    vivos = db > db.max() - 40
    exceso = np.maximum(db - np.percentile(db[vivos], 60), 0.0)
    red = np.minimum(exceso * (1 - 1 / ratio), max_db)
    at, so = np.exp(-b / (ataque_ms / 1000 * sr)), np.exp(-b / (soltado_ms / 1000 * sr))
    g, out = 0.0, np.empty(n)
    for i, x in enumerate(red):
        c = at if x > g else so
        g = c * g + (1 - c) * x
        out[i] = g
    gan = np.interp(np.arange(len(audio)), np.arange(n) * b + b / 2, -out)
    return audio * 10 ** (gan / 20)[:, None]


def limitar(audio, sr, techo_db=-1.0, ventana_ms=10.0, rapido_ms=60.0, lento_ms=500.0):
    """Limitador true peak de una pasada: mínimo móvil + ventana de Hann."""
    n, b = len(audio), 16
    objetivo = 10 ** ((techo_db - 0.1) / 20)
    pico = np.abs(signal.resample_poly(audio, 4, 1, axis=0)).max(axis=1)[: n * 4]
    m = -(-n // b)
    pico = np.pad(pico, (0, m * b * 4 - len(pico))).reshape(m, b * 4).max(axis=1)
    r = np.maximum(20 * np.log10(np.maximum(pico, 1e-9) / objetivo), 0.0)
    af, al = np.exp(-b / (rapido_ms / 1000 * sr)), np.exp(-b / (lento_ms / 1000 * sr))
    f = s = 0.0
    red = np.empty(m)
    for i, x in enumerate(r):          # pico suelto: suelta rápido; pasaje fuerte: sostiene
        f, s = max(x, f * af), al * s + (1 - al) * x
        red[i] = max(f, s)
    g = np.repeat(10 ** (-red / 20), b)[:n]
    w = int(ventana_ms / 1000 * sr) | 1
    hann = np.hanning(w + 2)[1:-1]
    g = minimum_filter1d(g, w + 2 * b)
    g = signal.fftconvolve(np.pad(g, w // 2, mode="edge"), hann / hann.sum(), mode="valid")
    out = audio * g[:, None]
    sobra = true_peak_db(out, sr) - techo_db
    return out * 10 ** (-sobra / 20) if sobra > 0 else out


def subir_volumen(audio, sr, target_lufs, techo_db=-1.0, redondear=False):
    """Busca la ganancia que da `target_lufs`, partiendo siempre del audio sin limitar."""
    def hacer(gan):
        x = audio * 10 ** (gan / 20)
        if redondear:                  # solo golpes, y como mucho 2 dB sobre el techo
            s = 10 ** ((techo_db + 2.0) / 20)
            x = _clipper_transitorios(x / s, sr, -2.0) * s
        return limitar(x, sr, techo_db)
    gan = target_lufs - lufs_integrado(audio, sr)
    if not np.isfinite(gan):
        return audio
    mejor = None
    for _ in range(5):
        y = hacer(gan)
        falta = target_lufs - lufs_integrado(y, sr)
        if mejor is None or abs(falta) < mejor[0]:
            mejor = (abs(falta), y)
        if abs(falta) < 0.1:
            break
        gan += falta * 1.2
    return mejor[1]


def colorear(x, sr, ref=None, sr_ref=None, **tono):
    """Tono, zonas y compresión, sin tocar el volumen: (audio, notas, dB por banda)."""
    notas, por_banda = [], {}
    tono.setdefault("norma", norma_biblioteca())
    if ref is not None or tono["norma"] is not None:
        f, d = curva_tono(x, sr, ref, sr_ref or sr, **tono)
        x = _aplicar_fir(x, _curva_fir_fina(f, d, sr))
        por_banda = {b: round(float(d[(f >= lo) & (f < hi)].mean()), 1)
                     for b, (lo, hi) in BANDAS_HZ.items() if ((f >= lo) & (f < hi)).any()}
        notas.append(f"tono: {d.min():+.1f} a {d.max():+.1f} dB")
    for zona, p in problemas_mezcla(x, sr).items():
        b, a = _peaking_biquad(p["freq"], p["corte_db"], p["q"], sr)
        x = signal.lfilter(b, a, x, axis=0)
        notas.append(f"{zona}: {p['corte_db']:+.1f} dB")
    return comprimir(x, sr), notas, por_banda


def master_v3(mezcla, sr, ref=None, sr_ref=None, target_lufs=-10.0, techo_db=-1.0, **tono):
    """Devuelve (master, antes_del_volumen, notas)."""
    x, notas, _ = colorear(declip_ligero(mezcla)[0], sr, ref, sr_ref, **tono)
    return subir_volumen(x, sr, target_lufs, techo_db), x, notas


if __name__ == "__main__":   # autocomprobación: techo, volumen y silencio
    sr = 48000
    t = np.arange(sr * 6) / sr
    r = np.random.default_rng(0)
    x = 0.2 * np.sin(2 * np.pi * 110 * t) + 0.05 * r.standard_normal(len(t))
    x[::sr // 2] += 0.9
    x = np.stack([x, x * 0.9], 1)
    y, _, _ = master_v3(x, sr, target_lufs=-10.0)
    assert len(y) == len(x) and true_peak_db(y, sr) <= -0.95, true_peak_db(y, sr)
    assert abs(lufs_integrado(y, sr) + 10) < 0.3, lufs_integrado(y, sr)
    assert np.isfinite(master_v3(np.zeros((sr * 2, 2)), sr)[0]).all()
    print("ok")
