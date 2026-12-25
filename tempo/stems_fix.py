"""Pone los stems de Moises a tempo fijo y genera un click exacto (método v0.4 de REGISTRO_app_tempo.md).

Uso: python stems_fix.py "<carpeta de stems, multipista o un audio>" "<carpeta salida>" [BPM | 0 = automático]
       [--compas=N] [--todo-a-tempo] [--seguir] [--fase=N] [--forzar-estirar]

--compas      pulsos por compás para el acento del click y el "1" (4 por defecto; 0 = solo pulso).
--todo-a-tempo endereza también lo que sube o baja de tempo (intros, finales, rubatos). Solo si se pide.
--seguir      no estira: el audio queda como el original y el click y el MIDI de tempo siguen sus variaciones.
--solo-pulso  a mano (HISTERIA 15/12): pulso fijo al BPM, corte antes de cada golpe de batería y corrido
              al 60 % hacia la grilla; platillos y adornos quedan como se tocaron. El 1 del compás cae en 0:00.
--auto        un solo botón (Bruno 15/12): decide solo el BPM, y si el tema ya va a tempo fijo solo asienta
              el pulso (--solo-pulso); si no, lo endereza entero (--todo-a-tempo).
--fase        fija en qué pulso cae el "1" (lo usa el botón "mover el 1" de Tempo Genius).

No depende de MixMaster. Necesita numpy, scipy, soundfile (lee MP3) y pylibrb (solo en modo estirar).
"""
import json
import re
import sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # la consola de Windows (cp1252) no acepta flechas
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import butter, resample_poly, sosfiltfilt

SR = 44100
REMUESTREO = None   # (hz, 440) con --afinar-440; lo fija main
RE_STEM = re.compile(r"-([^-]+)-[A-G][b#]? (major|minor)")   # sin ignorar mayúsculas ("LETRA")
RE_TEMA = re.compile(r"^(.*)-[A-G][b#]? (major|minor)-")
RE_BPM = re.compile(r"(\d+(?:\.\d+)?)bpm")
# batería por nombre: stem de Moises o pistas de una multipista (bombo, caja, overheads…)
RE_BATERIA = re.compile(r"(?<![a-z])(drums?|bater[a-zí]*|kick|bombo|snare|caja|toms?|hi-?hats?|"
                        r"hats?|overheads?|oh|rooms?|perc[a-zú]*)(?![a-z])", re.I)
RE_CLICK = re.compile(r"(?<![a-z])(click|metronome|metr[oó]nomo|claqueta)(?![a-z])", re.I)   # también "Click Track"

TOL_TEMPO = 0.03         # tramo a tempo: ±3 % del BPM
TOL_BPM_ESTUDIO = 0.0005  # ajuste lineal a ±0.05 %
TOL_TERCIO = 0.001       # cada tercio a ±0.1 %
MAX_SECCION_MS = 8.0     # ninguna sección de 24 tiempos corrida más de 8 ms
UMBRAL_CHEQUEO_MS = 2.0  # chequeo final: si la batería queda a más de 2 ms del click, se corre todo (precisión antes que musicalidad, Bruno 14/12)


# ---------- audio ----------

def cargar(path):
    try:
        x, sr = sf.read(str(path), dtype="float32", always_2d=True)
    except Exception:
        # M4A, WMA, AAC: soundfile no los lee; librosa usa ffmpeg (igual que MixMaster)
        try:
            import librosa
            y, sr = librosa.load(str(path), sr=None, mono=False)
        except Exception as e:
            raise SystemExit(f"No se pudo leer {Path(path).name}. Para M4A, WMA o AAC hace falta "
                             f"ffmpeg instalado (winget install ffmpeg). Detalle: {e}")
        x = np.atleast_2d(y).T.astype(np.float32)
    if sr != SR:
        x = resample_poly(x, SR, sr, axis=0).astype(np.float32)
    if REMUESTREO:   # afinar a 440 antes de medir: el estiramiento corrige el tiempo sobre el audio ya afinado
        x = resample_poly(x, *REMUESTREO, axis=0).astype(np.float32)
    return x


def suavizar(e, ms):
    n = max(1, int(SR * ms / 1000))
    return np.convolve(e, np.ones(n, np.float32) / n, mode="same")


def envolvente(x, ms=2):
    return suavizar(np.abs(x.mean(axis=1)), ms)


def desplazar(x, s):
    """Corre el audio s segundos (positivo = más tarde, agrega silencio; negativo = recorta el inicio)."""
    n = int(round(s * SR))
    if n >= 0:
        return np.concatenate([np.zeros((n, x.shape[1]), x.dtype), x])
    return x[-n:]


def alargar(x, n):
    """Completa con silencio hasta n muestras (un stem puede terminar antes que la batería)."""
    return x if len(x) >= n else np.pad(x, ((0, n - len(x)), (0, 0)))


# ---------- mediciones ----------

def detectar_clicks(x):
    e = suavizar(np.abs(x.mean(axis=1)), 1)
    umbral = 0.3 * np.percentile(e, 99.9)
    arriba = e > umbral
    subidas = np.flatnonzero(arriba[1:] & ~arriba[:-1]) + 1
    out = []
    for r in subidas:
        if not out or r - out[-1] > 0.1 * SR:
            out.append(r)
    return np.array(out) / SR


def ataque_erp(env, tiempos, pre=0.15, post=0.15):
    """Promedia env alrededor de los tiempos (ERP) y devuelve (ataque al 50 % del pico relativo al tiempo, pico)."""
    a, b = int(pre * SR), int(post * SR)
    idx = np.round(np.asarray(tiempos) * SR).astype(int)
    idx = idx[(idx - a >= 0) & (idx + b < len(env))]
    if len(idx) == 0:
        return None, 0.0
    seg = np.mean([env[i - a:i + b] for i in idx], axis=0)
    base = np.median(seg[:int(0.07 * SR)])
    lo, hi = a - int(0.08 * SR), a + int(0.08 * SR)
    pk = lo + int(np.argmax(seg[lo:hi]))
    pico = seg[pk] - base
    if pico <= 0:
        return None, 0.0
    mitad = base + 0.5 * pico
    j = pk
    while j > 0 and seg[j] > mitad:
        j -= 1
    d = seg[j + 1] - seg[j]
    frac = (mitad - seg[j]) / d if d else 0.0
    return (j + frac - a) / SR, float(pico)


def ajuste_local(y, mitad):
    """Valor y pendiente de una recta ajustada en una ventana de ±mitad alrededor de cada índice."""
    n = len(y)
    idx = np.arange(n)
    val, pend = np.empty(n), np.empty(n)
    for i in range(n):
        lo, hi = max(0, i - mitad), min(n, i + mitad + 1)
        p = np.polyfit(idx[lo:hi], y[lo:hi], 1)
        val[i], pend[i] = np.polyval(p, i), p[0]
    return val, pend


def medir_tiempos(env, guia, ventanas=(1, 4, 8)):
    """Corrige cada tiempo de la guía promediando la batería alrededor de él.

    Ventana adaptativa (14/12): 3 tiempos para seguir accelerandos y ritardandos; solo si ahí la batería
    es débil se amplía a 9 y a 17 tiempos (en Amor Eterno, en vivo, 17 fijos dejaban tramos a 49 ms).
    """
    off_global, pico_global = ataque_erp(env, guia)
    if off_global is None:
        raise SystemExit("No se encontró ataque de batería alrededor de los clicks.")
    n = len(guia)
    tiempos = np.empty(n)
    confiable = np.zeros(n, bool)
    for i in range(n):
        tiempos[i] = guia[i] + off_global
        for ventana in ventanas:
            lo, hi = max(0, i - ventana), min(n, i + ventana + 1)
            off, pico = ataque_erp(env, guia[lo:hi])
            if off is not None and pico > 0.35 * pico_global:
                tiempos[i], confiable[i] = guia[i] + off, True
                break
    return tiempos, confiable, off_global


def tramo_a_tempo(tiempos, bpm):
    _, pend = ajuste_local(tiempos, 4)
    ok = np.abs((60.0 / pend) / bpm - 1) < TOL_TEMPO
    corridas, i = [], 0
    while i < len(ok):
        if ok[i]:
            j = i
            while j < len(ok) and ok[j]:
                j += 1
            if j - i >= 8:
                corridas.append((i, j - 1))
            i = j
        else:
            i += 1
    if not corridas:
        raise SystemExit("No hay ningún tramo a tempo cerca del BPM indicado.")
    return corridas[0][0], corridas[-1][1]


def fase_downbeat(drums, tiempos, a, z):
    """La caja cae en 2 y 4; el bombo decide entre las dos fases posibles."""
    mono = drums.mean(axis=1)
    bombo = suavizar(np.abs(sosfiltfilt(butter(4, 120, "lowpass", fs=SR, output="sos"), mono)), 5)
    caja = suavizar(np.abs(sosfiltfilt(butter(4, [1500, 5000], "bandpass", fs=SR, output="sos"), mono)), 5)

    def fuerza(env):
        f = np.zeros(len(tiempos))
        for i, t in enumerate(tiempos):
            lo, hi = int((t - 0.02) * SR), int((t + 0.06) * SR)
            if lo >= 0 and hi < len(env):
                f[i] = env[lo:hi].max()
        return f

    fb, fc = fuerza(bombo), fuerza(caja)
    idx = np.arange(a, z + 1)
    caja_par = [fc[idx[idx % 2 == q]].mean() for q in (0, 1)]
    q = int(np.argmax(caja_par))          # paridad de los tiempos 2 y 4
    p0 = (q + 1) % 2
    puntaje = {}
    for p in (p0, p0 + 2):
        puntaje[p] = float(fb[idx[idx % 4 == p]].mean() - fb[idx[idx % 4 == (p + 2) % 4]].mean())
    p = max(puntaje, key=puntaje.get)
    return p, {"caja_por_paridad": [float(v) for v in caja_par], "bombo_por_fase": puntaje}


def secciones(env, tiempos, largo, con_bateria):
    """Desfase promedio de la batería respecto de los tiempos, por secciones (ms).

    Solo cuenta los tiempos donde hay batería: sin golpes no hay referencia y la sección queda en None.
    """
    out = []
    for i in range(0, len(tiempos), largo):
        t = tiempos[i:i + largo][con_bateria[i:i + largo]]
        off = ataque_erp(env, t)[0] if len(t) >= largo // 2 else None
        out.append(None if off is None else round(float(off) * 1000, 1))
    return out


def peor(secs):
    vals = [abs(v) for v in secs if v is not None]
    return max(vals) if vals else 0.0


# ---------- sin stems ----------

def sum_stems(xs):
    n = max(len(x) for x in xs)
    total = np.zeros((n, max(x.shape[1] for x in xs)), np.float32)
    for x in xs:
        total[:len(x), :x.shape[1]] += x
    return total


def separar_bateria(x):
    """Separa la batería con HT Demucs (mismo uso que mixmaster/separacion.py, copiado para no depender)."""
    import torch
    from demucs.apply import apply_model
    from demucs.pretrained import get_model
    modelo = get_model("htdemucs")
    modelo.eval()
    if x.shape[1] == 1:
        x = np.repeat(x, 2, axis=1)
    if modelo.samplerate != SR:
        x = resample_poly(x, modelo.samplerate, SR, axis=0)
    wav = torch.tensor(x.T, dtype=torch.float32)
    ref = wav.mean(0)
    media, desvio = ref.mean(), ref.std() + 1e-8
    with torch.no_grad():
        fuentes = apply_model(modelo, ((wav - media) / desvio)[None], device="cpu",
                              split=True, overlap=0.25, progress=False)[0]
    drums = (fuentes[modelo.sources.index("drums")] * desvio + media).numpy().T
    if modelo.samplerate != SR:
        drums = resample_poly(drums, SR, modelo.samplerate, axis=0)
    return drums.astype(np.float32)


def pulsos_modelo(mezcla):
    """Pulsos y "1" con Beat This! (funciona en cualquier compás). (None, None) si no está instalado."""
    try:
        from beat_this.inference import Audio2Beats
    except ImportError:
        return None, None
    beats, downs = Audio2Beats(checkpoint_path="final0", device="cpu", dbn=False)(mezcla.mean(axis=1), SR)
    return np.asarray(beats, float), np.asarray(downs, float)


def clicks_detector(drums, bpm):
    """Respaldo sin Beat This!: pulsos de librosa sobre la batería."""
    import librosa
    onset = librosa.onset.onset_strength(y=drums.mean(axis=1), sr=SR, hop_length=256)
    _, beats = librosa.beat.beat_track(onset_envelope=onset, sr=SR, hop_length=256, start_bpm=bpm or 120.0,
                                       tightness=400, units="time")
    return beats


def cambiar_nivel_clicks(clicks, bpm, env):
    """Lleva los pulsos al BPM indicado tramo por tramo cuando están en 3:2, 2:3, 2:1 o 1:2.

    HISTERIA (15/12): pulso real 90 y Moises/el modelo marcan 135 (tresillos de negra) en unas partes y
    90 en otras. Se camina por la serie de clicks avanzando, en cada tramo, los clicks que mide un pulso;
    la fase que gana es la que más coincide con la batería.
    """
    n = len(clicks)
    if n < 8:
        return clicks
    d = np.diff(clicks)
    loc = np.array([np.median(d[max(0, i - 4):i + 4]) for i in range(len(d))])
    opciones = np.array([1.0, 1.5, 2 / 3, 2.0, 0.5])
    k = opciones[np.argmin(np.abs(np.log((60.0 / bpm / loc)[:, None] / opciones)), axis=1)]
    if (k == 1).all():
        return clicks

    def caminar(fase):
        pos, out = fase, []
        while pos <= n - 1:
            out.append(np.interp(pos, np.arange(n), clicks))
            pos += k[min(int(pos), len(k) - 1)]
        return np.array(out)

    print(f"  pulsos en otra subdivisión ({np.mean(k != 1) * 100:.0f} % del tema): se llevan a {bpm:g} BPM")
    return max((caminar(f) for f in (0.0, 0.5, 1.0)), key=lambda t: ataque_erp(env, t)[1])


def ajustar_nivel(beats, bpm):
    """Si el detector marcó corcheas o blancas, lleva los pulsos al nivel del BPM indicado."""
    P = 60.0 / bpm
    paso = np.median(np.diff(beats))
    if paso < 0.75 * P:
        beats = beats[::2]
    elif paso > 1.5 * P:
        beats = np.sort(np.concatenate([beats, (beats[:-1] + beats[1:]) / 2]))
    return beats


def regularizar_pulsos(beats):
    """Rellena pulsos que el detector se saltó y quita los dobles, para que la cuenta no se corra."""
    beats = np.asarray(beats, float)
    d0 = np.median(np.diff(beats))
    out = [beats[0]]
    for b in beats[1:]:
        prev = out[-1]
        gap = b - prev
        if gap < 0.5 * d0:
            continue
        n = max(1, int(round(gap / d0)))
        out.extend(prev + gap * k / n for k in range(1, n))
        out.append(b)
    return np.array(out)


def bpm_de_pulsos(beats):
    """BPM con el ajuste lineal de todos los pulsos (la mediana sola sale cuantizada a 20 ms
    con Beat This!: 140 daba 143). Entero si está a menos de 0.3 de uno, si no con un decimal."""
    b = 60.0 / np.polyfit(np.arange(len(beats)), beats, 1)[0]
    return float(round(b)) if abs(b - round(b)) < 0.3 else round(b, 1)


# ---------- estirar ----------

def estirar(x, mapa, largo):
    """Estira siguiendo el mapa (muestra real → muestra en la grilla) sin cambiar el tono.

    pylibrb no acepta el mapa de Rubber Band (set_keyframe_map falla), así que se usa el modo en tiempo
    real cambiando la proporción tramo a tramo para que cada tiempo caiga donde indica el mapa.
    """
    import pylibrb as rb
    O = rb.Option
    opciones = (O.PROCESS_REALTIME | O.ENGINE_FASTER | O.TRANSIENTS_CRISP | O.DETECTOR_COMPOUND
                | O.PHASE_INDEPENDENT | O.WINDOW_SHORT)   # equivale a R2 --crisp 6
    a = np.ascontiguousarray(x.T, dtype=np.float32)
    n = a.shape[1]
    puntos = [(0, 0)] + mapa + [(n, largo)]
    st = rb.RubberBandStretcher(SR, a.shape[0], opciones, puntos[1][1] / max(1, puntos[1][0]), 1.0)
    quitar = st.get_start_delay()
    st.process(np.zeros((a.shape[0], st.get_preferred_start_pad()), np.float32))
    out, virtual, k, i = [], 0.0, 0, 0
    while i < n:
        while k < len(puntos) - 2 and i >= puntos[k + 1][0]:
            k += 1
        o1, d1 = puntos[k + 1]
        fin = min(i + 1024, o1, n)
        ratio = min(2.0, max(0.5, (d1 - virtual) / (o1 - i)))
        st.time_ratio = ratio
        st.process(a[:, i:fin], final=fin >= n)
        virtual += (fin - i) * ratio
        i = fin
        while (m := st.available()) > 0:
            out.append(st.retrieve(m))
    y = np.concatenate(out, axis=1).T[quitar:]
    if len(y) < largo:
        y = np.concatenate([y, np.zeros((largo - len(y), y.shape[1]), y.dtype)])
    return y[:largo]


def procesar(x, plan):
    """Aplica el plan (desplazar y, si corresponde, estirar) a un stem."""
    y = desplazar(x, plan["s_ini"])
    if plan["mapa"] is not None:
        y = estirar(y, plan["mapa"], len(y) + plan["extra"])
    if plan.get("afinar", 1.0) != 1.0:
        y = afinar(y, plan["afinar"])
    return desplazar(y, plan["s_fin"])


def afinar(x, escala):
    """Cambia la afinación sin tocar el tiempo (por ejemplo 441 → 440 Hz)."""
    import pylibrb as rb
    O = rb.Option
    a = np.ascontiguousarray(x.T, dtype=np.float32)
    st = rb.RubberBandStretcher(SR, a.shape[0], O.PROCESS_OFFLINE | O.ENGINE_FINER, 1.0, escala)
    st.set_expected_input_duration(a.shape[1])
    st.study(a, final=True)
    st.process(a, final=True)
    out = []
    while (n := st.available()) > 0:
        out.append(st.retrieve(n))
    y = np.concatenate(out, axis=1).T
    if len(y) < len(x):
        y = np.concatenate([y, np.zeros((len(x) - len(y), y.shape[1]), y.dtype)])
    return y[:len(x)]


def downbeat_modelo(downs, tiempos, a, z, n_comp):
    """Fase del "1" según los downbeats de Beat This!, para compases de `n_comp` pulsos."""
    if downs is None or n_comp < 1:
        return None, None
    votos = np.zeros(n_comp)
    for d in downs:
        i = int(np.argmin(np.abs(tiempos - d)))
        if a <= i <= z and abs(tiempos[i] - d) < 0.1:
            votos[i % n_comp] += 1
    if votos.sum() < 8:
        return None, votos.tolist()
    return int(np.argmax(votos)), votos.tolist()


def mmss(t):
    return f"{int(t // 60)}:{int(t % 60):02d}"


def armar_mapa(origen, destino, n_entrada):
    mapa, ult_o, ult_d = [], 0, 0
    for o, d in zip(np.round(origen * SR).astype(int), np.round(destino * SR).astype(int)):
        if 0 < o < n_entrada and o > ult_o and d > ult_d:
            mapa.append((int(o), int(d)))
            ult_o, ult_d = o, d
    return mapa


# ---------- mapa de tempo MIDI ----------

def _vlq(n):
    out = [n & 0x7F]
    n >>= 7
    while n:
        out.insert(0, (n & 0x7F) | 0x80)
        n >>= 7
    return bytes(out)


def escribir_midi(path, tiempos, indices, idx_uno, tick_uno, ppq=960, pulsos_compas=4):
    """Mapa de tempo (.mid) que sigue al click, también en los tramos libres; el "1" cae en inicio de compás."""
    tc = pulsos_compas * ppq
    ticks = (np.asarray(indices) - idx_uno) * ppq + tick_uno
    if ticks[0] < 0:
        ticks += int(np.ceil(-ticks[0] / tc)) * tc
    if ticks[0] == 0 and tiempos[0] > 0.001:
        ticks += tc
    eventos = []   # (tick, microsegundos por negra)
    if ticks[0] > 0:
        eventos.append((0, tiempos[0] / (ticks[0] / ppq) * 1e6))
    for k in range(len(tiempos) - 1):
        eventos.append((int(ticks[k]), (tiempos[k + 1] - tiempos[k]) * 1e6))
    pista = bytearray(b"\x00\xff\x58\x04" + bytes([pulsos_compas]) + b"\x02\x18\x08")   # n/4
    ultimo = 0
    for tick, us in eventos:
        us = int(round(min(max(us, 1), 0xFFFFFF)))
        pista += _vlq(tick - ultimo) + b"\xff\x51\x03" + us.to_bytes(3, "big")
        ultimo = tick
    pista += b"\x00\xff\x2f\x00"
    cab = b"MThd" + (6).to_bytes(4, "big") + (0).to_bytes(2, "big") + (1).to_bytes(2, "big") + ppq.to_bytes(2, "big")
    Path(path).write_bytes(cab + b"MTrk" + len(pista).to_bytes(4, "big") + bytes(pista))


def etiquetar_bpm(salida, etiqueta, bpm):
    """Tempo incrustado en cada FLAC (BPM y TEMPO), sin tocar el audio. Regla de Bruno (14/12)."""
    try:
        from mutagen.flac import FLAC
    except ImportError:
        print("  aviso: falta mutagen (pip install mutagen): los FLAC salen sin el tempo incrustado")
        return
    for f in salida.glob(f"*{etiqueta}.flac"):
        a = FLAC(str(f))
        a["BPM"] = a["TEMPO"] = f"{bpm:g}"
        a.save()


# ---------- click ----------

def generar_click(tiempos, acentos, largo):
    y = np.zeros(largo, np.float32)
    n = int(0.03 * SR)
    t = np.arange(n) / SR
    env = np.exp(-t * 150)
    tonos = {True: (np.sin(2 * np.pi * 1500 * t) * env * 0.8).astype(np.float32),
             False: (np.sin(2 * np.pi * 1000 * t) * env * 0.6).astype(np.float32)}
    for ti, ac in zip(tiempos, acentos):
        i = int(round(ti * SR))
        if 0 <= i < largo:
            k = min(n, largo - i)
            y[i:i + k] += tonos[bool(ac)][:k]
    return np.stack([y, y], axis=1)


# ---------- principal ----------

def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    forzar = "--forzar-estirar" in sys.argv
    fase_forzada = next((int(x.split("=")[1]) for x in sys.argv if x.startswith("--fase=")), None)
    # pulsos por compás para el acento del click y el "1"; 0 = solo pulso (el compás lo pone Bruno)
    n_comp = next((int(x.split("=")[1]) for x in sys.argv if x.startswith("--compas=")), 4)
    # enderezar también lo que sube o baja: solo si se pide (Bruno, 13/10: "solo si la presiono")
    todo_a_tempo = "--todo-a-tempo" in sys.argv
    # seguir al tema: no se estira nada; el click y el MIDI de tempo copian sus variaciones
    seguir = "--seguir" in sys.argv
    afinar_440 = "--afinar-440" in sys.argv
    solo_pulso = "--solo-pulso" in sys.argv
    auto = "--auto" in sys.argv
    if len(args) < 2:
        raise SystemExit(__doc__)
    entrada, salida = Path(args[0]), Path(args[1])
    nombre = entrada.stem if entrada.is_file() else entrada.name
    m = RE_BPM.search(nombre)
    bpm = float(args[2]) if len(args) > 2 and float(args[2]) > 0 else (float(m.group(1)) if m else None)
    if auto and not (len(args) > 2 and float(args[2]) > 0):
        bpm = None   # 17/12: Moises puso 135 en un tema a 90; en --auto el BPM lo mide la app
    mt = RE_TEMA.match(nombre)
    tema = mt.group(1).strip() if mt else nombre

    stems = {}
    for f in ([entrada] if entrada.is_file() else sorted(entrada.iterdir())):
        if f.suffix.lower() not in (".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aiff", ".aif", ".wma", ".aac", ".mp4"):
            continue
        ms = RE_STEM.search(f.stem)
        stems[ms.group(1) if ms else f.stem] = f
    clicks_pista = [k for k in stems if RE_CLICK.search(k)]
    n_click = clicks_pista[0] if clicks_pista else None
    mh = re.search(r"(\d{3})hz", nombre) or next(   # Moises pone los Hz en cada archivo, no en la carpeta
        (m for m in (re.search(r"(\d{3})hz", f.stem) for f in stems.values()) if m), None)
    hz = int(mh.group(1)) if mh else 440
    if afinar_440 and hz != 440:
        # 15/12: pylibrb con cambio de tono corría el audio hasta 100 ms (medido); remuestrear no corre nada
        global REMUESTREO
        REMUESTREO = (hz, 440)
        print(f"  afinando {hz} → 440 Hz ({1200 * np.log2(440.0 / hz):.1f} cents) al cargar")
    musicales = [k for k in stems if k not in clicks_pista]
    n_bateria = [k for k in musicales if RE_BATERIA.search(k)]
    if not musicales:
        raise SystemExit("No hay audio en la entrada.")
    print(f"{tema} | {f'{bpm:g} BPM' if bpm else 'BPM automático'} | stems: {', '.join(musicales)}")
    try:   # estimación barata (solo cabeceras): cada pista se carga entera en float32
        minutos = max(sf.info(str(stems[k])).duration for k in musicales) / 60
        gb = minutos * 60 * SR * 2 * 4 * 6 / 1e9    # ~6 copias estéreo a la vez en el peor paso
        if gb > 6:
            print(f"  aviso: tema de {minutos:.0f} min, puede necesitar ~{gb:.0f} GB de RAM")
    except Exception:
        pass

    if n_bateria:
        if len(n_bateria) > 1:
            print(f"  batería de referencia: suma de {', '.join(n_bateria)}")
        drums = None                       # de a una pista: una multipista grande no llena la RAM
        for k in n_bateria:
            x = cargar(stems[k])
            drums = x if drums is None else sum_stems([drums, x])
    else:
        print("  sin stem de batería: se separa con Demucs (unos minutos)…")
        drums = separar_bateria(sum_stems([cargar(stems[k]) for k in musicales]))
    env = envolvente(drums)
    if auto and "--parte" not in sys.argv and partir_en_silencios(stems, musicales, drums, salida, sys.argv):
        return
    if auto:
        fijo, bpm_a = tempo_fijo(drums, bpm)
        if not fijo and len(drums) / SR * bpm_a / 60 < 40:
            # 17/12: una intro de 20 pulsos no le alcanza al modelo para enderezar: se asienta el pulso
            print("  tramo corto: se asienta el pulso")
            fijo = True
        print(f"  {bpm_a:g} BPM, " + ("tempo fijo: solo se asienta el pulso" if fijo else "el tempo se mueve: se endereza todo"))
        solo_pulso, todo_a_tempo = fijo, not fijo
        bpm = bpm or bpm_a   # 17/12: también si se mueve; el modelo daba 94 en un tema a 90
    if solo_pulso:
        return cuadrar_pulso(stems, musicales, n_bateria, drums, bpm, n_comp, fase_forzada, salida, tema)

    # inicio de la música (para dejar como máximo un compás de click antes)
    inicio = None
    mezcla_in = None
    for k in musicales:
        x = drums if [k] == n_bateria else cargar(stems[k])
        mezcla_in = x.copy() if mezcla_in is None else sum_stems([mezcla_in, x])
        e = suavizar(np.abs(x.mean(axis=1)), 50)
        on = np.flatnonzero(e > 0.02 * e.max())
        if len(on):
            t = on[0] / SR
            inicio = t if inicio is None else min(inicio, t)
        del x

    # guía de tiempos: el metrónomo de Moises o, si no hay, los pulsos de Beat This! (cualquier compás)
    downs = None
    if n_click:
        clicks = detectar_clicks(cargar(stems[n_click]))
        dur_click = sf.info(str(stems[n_click])).duration
        dur_tema = max(sf.info(str(stems[k])).duration for k in musicales)
        dc = np.diff(clicks) if len(clicks) > 2 else np.array([1.0])
        # Moises falla seguido (HISTERIA 15/12): click de 60 s en un tema de 3:42 que además salta de
        # 90 a 135 (tresillos de negra). Un click así no sirve de guía: se usa el modelo.
        if dur_click < 0.9 * dur_tema or np.percentile(dc, 95) / np.percentile(dc, 5) > 1.3:
            print(f"  el click de Moises no es confiable (dura {dur_click:.0f} de {dur_tema:.0f} s "
                  f"o cambia de velocidad): se usa el modelo entrenado")
            n_click = None
        elif bpm:
            clicks = cambiar_nivel_clicks(clicks, bpm, env)
    if not n_click:
        print("  sin metrónomo: los pulsos salen del modelo entrenado (Beat This!)…")
        clicks, downs = pulsos_modelo(mezcla_in)
        if clicks is None:
            print("  Beat This! no está instalado: se usa el detector de librosa")
            clicks = clicks_detector(drums, bpm)
    if len(clicks) < 32:
        raise SystemExit("La guía de tiempos tiene muy pocos pulsos: ¿el tema tiene un pulso claro?")
    if not n_click:
        clicks = regularizar_pulsos(clicks)
    bpm_detectado = bpm is None
    if bpm_detectado:
        bpm = bpm_de_pulsos(clicks)
        print(f"  BPM detectado: {bpm:g}")
    elif not n_click:
        clicks = regularizar_pulsos(ajustar_nivel(cambiar_nivel_clicks(clicks, bpm, env), bpm))

    guia, _ = ajuste_local(clicks, 8)          # el click de Moises redondea a 20 ms: se suaviza
    tiempos, confiable, off_global = medir_tiempos(env, guia)
    # --todo-a-tempo (13/10): también lo que sube o baja (intros, finales, rubatos) va a la grilla del
    # DAW. Solo si se pide: Un adorador tenía una intro a ~136 y la banda entra a 150,72.
    a, z = (0, len(tiempos) - 1) if todo_a_tempo else tramo_a_tempo(tiempos, bpm)

    # el "1": solo importa si se eligió compás; la heurística de caja en 2 y 4 sirve solo para 4/4
    if n_comp == 4:
        fase, fase_info = fase_downbeat(drums, tiempos, a, z)
    else:
        fase, fase_info = 0, {}
    fase_info["heuristica"] = fase if n_comp == 4 else None
    if n_comp > 0:
        if downs is None:
            print("  buscando el 1 con el modelo entrenado…")
            _, downs = pulsos_modelo(mezcla_in)
        fase_mod, votos = downbeat_modelo(downs, tiempos, a, z, n_comp)
        fase_info["modelo_votos"] = votos
        if fase_mod is not None:
            fase_info["modelo"] = fase_mod
            fase = fase_mod
        if fase_forzada is not None:
            fase_info["detectada"], fase = fase, fase_forzada % n_comp
    del mezcla_in
    P = 60.0 / bpm
    pc = n_comp if n_comp > 0 else 4      # pulsos por compás para ubicar la grilla y el MIDI
    compas = pc * P

    j = np.arange(a, z + 1)
    tt = tiempos[a:z + 1]
    bpm_ajuste = 60.0 / np.polyfit(j, tt, 1)[0]
    tercios = [60.0 / np.polyfit(jj, t3, 1)[0] for jj, t3 in zip(np.array_split(j, 3), np.array_split(tt, 3))]
    resid = tt - j * P
    resid -= resid[confiable[a:z + 1]].mean()
    cb = confiable[a:z + 1]
    secs24 = [float(np.mean(resid[i:i + 24][cb[i:i + 24]]) * 1000) for i in range(0, len(resid), 24)
              if cb[i:i + 24].sum() >= 12]
    estudio = (not forzar and abs(bpm_ajuste / bpm - 1) < TOL_BPM_ESTUDIO
               and all(abs(b / bpm - 1) < TOL_TERCIO for b in tercios)
               and max(abs(v) for v in secs24) <= MAX_SECCION_MS)

    # grilla de salida: el "1" en inicio de compás, con la música dentro del primer compás
    jd = next(i for i in range(a, z + 1) if n_comp == 0 or (i - fase) % n_comp == 0)
    rel = (j - jd) * P
    s_base = float(np.mean(rel - tt)) if estudio else rel[0] - tt[0]
    K = int(np.ceil((0.05 - inicio - s_base) / compas))
    destino_tempo = rel + K * compas
    s_ini = s_base + K * compas
    print(f"ajuste {bpm_ajuste:.4f} BPM | tercios {', '.join(f'{b:.3f}' for b in tercios)} | "
          f"peor sección {max(abs(v) for v in secs24):.1f} ms | modo {'ESTUDIO' if estudio else 'ESTIRAR'} | a tempo: tiempos {a}-{z} de {len(tiempos)}")

    # destino de todos los tiempos (los tramos libres conservan su forma)
    destino = tiempos + s_ini
    if not estudio:
        destino[a:z + 1] = destino_tempo
        destino[z + 1:] = tiempos[z + 1:] + (destino_tempo[-1] - tiempos[z])
    else:
        destino[a:z + 1] = destino_tempo
    if seguir:
        # --seguir (19/10): el audio queda como el original y es el click y el mapa de tempo los que
        # siguen sus variaciones (Bruno: "mantener las variaciones del original y ponerlo al DAW")
        estudio = True
        s_ini = 0.0
        destino = tiempos.copy()
        a, z = 0, len(tiempos) - 1
        K = int(np.floor(destino[jd] / compas + 1e-9))   # compases enteros antes del primer "1"
        print(f"  modo seguir: el audio no se toca; el click y el mapa de tempo siguen al tema")

    log = {"tema": tema, "bpm": bpm, "bpm_ajuste": round(bpm_ajuste, 4), "tercios": [round(b, 4) for b in tercios],
           "secciones_24_ms": [round(v, 1) for v in secs24], "modo": "estudio" if estudio else "estirar",
           "offset_click_bateria_ms": round(off_global * 1000, 1), "tiempos_confiables": int(confiable.sum()),
           "tiempos": len(tiempos), "tramo_a_tempo": {"desde_tiempo": a, "hasta_tiempo": z,
           "desde_s": round(tiempos[a], 2), "hasta_s": round(tiempos[z], 2)},
           "inicio_libre": a > 0, "final_libre": z < len(tiempos) - 1,
           "downbeat_fase": fase, "downbeat_detalle": fase_info, "inicio_musica_s": round(inicio, 3),
           "compas": n_comp, "bpm_detectado": bpm_detectado, "todo_a_tempo": todo_a_tempo}
    if seguir:
        log["modo"] = "seguir"

    # plan y pasadas sobre la batería
    if estudio:
        plan = {"s_ini": s_ini, "mapa": None, "extra": 0, "s_fin": 0.0}
        d_out = procesar(drums, plan)
    else:
        n_in = len(drums) + int(round(s_ini * SR))
        extra = int(round((destino[-1] - (tiempos[-1] + s_ini)) * SR))
        origen = tiempos[a:z + 1] + s_ini
        # pasadas hasta converger (14/12): media corrección mientras mejore (la completa a veces se pasaba,
        # Tengo Sed 6.6 → 13.2 ms); cuando deja de mejorar, una última tanda con corrección completa
        # desde la mejor; siempre se queda la mejor pasada.
        objetivo, paso, mejor, errores = destino_tempo.copy(), 0.5, None, []
        for k in range(8):
            plan = {"s_ini": s_ini, "mapa": armar_mapa(origen, objetivo, n_in), "extra": extra, "s_fin": 0.0}
            d_k = procesar(drums, plan)
            env_o = envolvente(d_k)
            error = peor(secciones(env_o, destino_tempo, 32, confiable[a:z + 1]))
            print(f"  pasada {k + 1}: peor sección {error:.1f} ms")
            errores.append(round(error, 1))
            if mejor is None or error < mejor[0]:
                medidos, conf_k, _ = medir_tiempos(env_o, destino_tempo)
                resto = medidos - destino_tempo
                # el corrimiento parejo (recta) se mide con todos los golpes y se corrige entero; la media
                # corrección no lo agarraba (Amor Eterno v6: de −1 a −22 ms a lo largo del tema)
                idx = np.arange(len(resto))
                ok = conf_k & cf_ok if (cf_ok := confiable[a:z + 1]).any() else conf_k
                recta = np.polyval(np.polyfit(idx[ok], resto[ok], 1), idx) if ok.sum() > 8 else 0.0
                mejor = (error, plan, d_k, objetivo, resto, recta)
            elif paso < 1.0:
                paso = 1.0
            else:
                break
            objetivo = mejor[3] - mejor[5] - paso * (mejor[4] - mejor[5])
        error, plan, d_out = mejor[:3]
        log["pasadas_peor_seccion_ms"] = errores

    log["afinacion_hz"] = hz
    if REMUESTREO:
        log["afinado_a_440_cents"] = round(1200 * np.log2(440.0 / hz), 1)

    # chequeo final independiente: batería de salida contra el click de salida
    env_o = envolvente(d_out)
    # solo tiempos con batería: los vacíos metían ruido y corrían todo el tema (Amor Eterno 14/12: −21 ms falsos)
    off_final, _ = ataque_erp(env_o, destino[a:z + 1][confiable[a:z + 1]])
    if not seguir and off_final is not None and abs(off_final * 1000) > UMBRAL_CHEQUEO_MS:
        plan["s_fin"] = -off_final
        d_out = desplazar(d_out, -off_final)
        env_o = envolvente(d_out)
        print(f"  chequeo final: corrido {off_final * 1000:+.1f} ms → se corrige")
    verif = secciones(env_o, destino[a:z + 1], 32, confiable[a:z + 1])
    log["chequeo_final_ms"] = None if off_final is None else round(off_final * 1000, 1)
    log["verificacion_secciones_32_ms"] = verif
    print(f"  verificación por secciones de 32 tiempos (ms): {verif}")
    # juez golpe a golpe (14/12): cada tiempo con batería contra su click (promedio de 3 golpes)
    ds, cf = destino[a:z + 1], confiable[a:z + 1]
    golpes = [ataque_erp(env_o, ds[max(0, i - 1):i + 2])[0] for i in range(len(ds)) if cf[i]]
    golpes = np.abs([g for g in golpes if g is not None]) * 1000
    if len(golpes):
        log["golpe_a_golpe_ms"] = {"p95": round(float(np.percentile(golpes, 95)), 1),
                                   "peor": round(float(golpes.max()), 1)}
        print(f"  golpe a golpe: 95 % de los tiempos a ≤{log['golpe_a_golpe_ms']['p95']} ms, "
              f"peor {log['golpe_a_golpe_ms']['peor']} ms")

    # avisos para el reporte
    avisos = []
    i = 0
    while i < len(confiable):
        if not confiable[i]:
            j = i
            while j < len(confiable) and not confiable[j]:
                j += 1
            if j - i >= 8:
                avisos.append(f"sin batería en {mmss(tiempos[i])}–{mmss(tiempos[j - 1])}: ahí el click se extrapola")
            i = j
        else:
            i += 1
    if a > 0:
        avisos.append(f"inicio libre hasta {mmss(tiempos[a])}: el click sigue a la música")
    if z < len(tiempos) - 1:
        avisos.append(f"final libre desde {mmss(tiempos[z])}: el click sigue a la música")
    if n_comp > 0:
        if fase_info.get("modelo") is None:
            avisos.append("el 1 no lo confirmó el modelo: revisarlo de oído")
        elif fase_info["heuristica"] is not None and fase_info["modelo"] != fase_info["heuristica"]:
            avisos.append("el modelo y la heurística no coinciden en el 1: confirmar de oído")
    if todo_a_tempo:
        _, pend = ajuste_local(tiempos, 4)
        desvio = np.abs((60.0 / pend) / bpm - 1)
        if desvio.max() > 0.08:
            k = int(np.argmax(desvio))
            avisos.append(f"cerca de {mmss(tiempos[k])} el tempo original se aleja {desvio[k]:.0%}: "
                          "ahí el audio se estira mucho y puede notarse")
    for k, v in enumerate(verif):
        if v is not None and abs(v) > 8:
            avisos.append(f"sección desde {mmss(destino[a + 32 * k])} corrida {v:+.1f} ms")
    log["avisos"] = avisos
    for av in avisos:
        print(f"  aviso: {av}")

    # click: tiempos de salida + cuenta previa hacia atrás hasta 0
    previos = []
    t = destino[0] - P
    while t > -1e-6:
        previos.insert(0, t)
        t -= P
    click_t = np.concatenate([previos, destino])
    indices = np.concatenate([np.arange(-len(previos), 0), np.arange(len(destino))])
    acentos = (indices - fase) % n_comp == 0 if n_comp > 0 else np.zeros(len(indices), bool)

    # salida: cada archivo con el BPM en el nombre, para ponerlo en el DAW (regla de Bruno, 7 y 8/10)
    salida.mkdir(parents=True, exist_ok=True)
    etiqueta = f"{bpm:g}bpm"
    mezcla = None
    for k in musicales:
        # al menos tan larga como la batería: el estirado reparte sobre ese largo
        y = d_out if [k] == n_bateria else procesar(alargar(cargar(stems[k]), len(drums)), plan)
        if len(musicales) > 1:
            sf.write(str(salida / f"{nombre_pista(k)} {etiqueta}.flac"), y, SR, subtype="PCM_24")
        if mezcla is None:
            mezcla = np.zeros((len(y), 2), np.float32) + y[:, :2]   # pistas mono o estéreo
        else:
            n = max(len(mezcla), len(y))
            mezcla = np.pad(mezcla, ((0, n - len(mezcla)), (0, 0)))
            mezcla[:len(y)] += y[:, :2]
        print(f"  {k} listo")
    pico = float(np.abs(mezcla).max())
    if pico > 0.999:
        mezcla *= 0.999 / pico
        log["mezcla_bajada_db"] = round(20 * np.log10(0.999 / pico), 2)
    sf.write(str(salida / f"Mezcla {etiqueta}.flac"), mezcla, SR, subtype="PCM_24")
    sf.write(str(salida / f"Click {etiqueta}.flac"), generar_click(click_t, acentos, len(mezcla)), SR, subtype="PCM_24")
    if seguir:   # Bruno no usa el MIDI al estirar (14/12); en "Seguir al tema" es lo que mueve la grilla
        escribir_midi(salida / f"Tempo {etiqueta}.mid", click_t, indices, jd, K * pc * 960, pulsos_compas=pc)
    etiquetar_bpm(salida, etiqueta, bpm)
    log["desplazamiento_s"] = round(s_ini + plan["s_fin"], 4)
    log["inicio_musica_salida_s"] = round(inicio + s_ini + plan["s_fin"], 3)
    (salida / "log.json").write_text(json.dumps(log, ensure_ascii=False, indent=2, default=float), encoding="utf-8")
    (salida / "REPORTE.txt").write_text(reporte(log, verif), encoding="utf-8")
    print(f"Listo: {salida}")


def bpm_grilla(e, fr, lo=60.0, hi=200.0, ventana_s=20.0, grave=None):
    """BPM cuya grilla fija cae en los golpes más fuertes, de 60 a 200.
    HISTERIA Estaba aquí pensando (17/12): da 90 con el doble de fuerza que 135 o 180, y 76 en la intro
    lenta, donde el detector daba 94.3, 60.7 y 104.7.

    25/12: se mide por ventanas de 20 s, cada una con su fase. Con el tema entero, el paso de 0.25 BPM se
    corría hasta medio pulso y daba 62 en un tema a 120.12. Después se corrige la octava: la grilla de la
    mitad cae solo en la caja y ganaba siempre (128 salía 64). `grave` = golpes por debajo de 250 Hz."""
    g = e if grave is None else grave
    # con el grave sumado: los platillos en corcheas solos hacían ganar a 60 en un tema a 90
    suma = e / (e.mean() + 1e-9) + g / (g.mean() + 1e-9)
    largo = min(len(e), int(ventana_s * fr))
    inicios = np.unique(np.linspace(0, len(e) - largo, max(1, min(8, len(e) // largo))).astype(int))

    def por_fase(env, c):
        """Fuerza media por ventana y por fase de la grilla a c BPM."""
        per = 60.0 / c * fr
        fases = np.arange(0, per, 0.5)
        k = np.arange(max(1, int((largo - per) / per)))
        idx = (fases[:, None] + k[None] * per).astype(int)
        return np.array([env[i + idx].mean(axis=1) for i in inicios])

    cands = np.exp(np.arange(np.log(lo), np.log(hi), 0.015 / ventana_s))   # se corre ≤ 8 ms por ventana
    c = float(cands[int(np.argmax([por_fase(suma, c).max(axis=1).mean() for c in cands]))])

    def entre_golpes(c):
        """Fuerza de los golpes que caen justo entre los pulsos, respecto de los pulsos (0 a 1)."""
        m = por_fase(g, c)
        medio = m.shape[1] // 2
        p = m.argmax(axis=1)
        filas = np.arange(len(m))
        cerca = [m[filas, (p + medio + d) % m.shape[1]] for d in (-2, -1, 0, 1, 2)]
        return float(np.max(cerca, axis=0).mean() / (m[filas, p].mean() + 1e-9))
    # confusión 3:2 (60 por 90, 135 por 90): decide el bombo, que no toca en las corcheas del platillo
    fuerza = {x: por_fase(g, x).max(axis=1).mean() for x in (c, c * 1.5, c / 1.5) if lo <= x <= hi}
    otro = max(fuerza, key=fuerza.get)
    if fuerza[otro] > 1.15 * fuerza[c]:
        c = otro

    # shortcut: 150 a 200 BPM sale a la mitad (misma grilla); si hace falta, pedir el BPM en la ventana
    while c >= 150 or c / 2 >= lo:   # se parte del pulso lento y sube solo si hay golpes en el medio
        c /= 2
    if c * 2 < 150 and entre_golpes(c) >= 0.4:
        c *= 2
    return c


def medir_bpm(mono):
    import librosa
    e = librosa.onset.onset_strength(y=mono, sr=SR, hop_length=512)
    # energía real por debajo de 250 Hz (no en dB): en dB un platillo suave pesaba como un bombo
    bajo = np.abs(sosfiltfilt(butter(4, 250, "lowpass", fs=SR, output="sos"), mono))
    n = len(bajo) // 512
    nivel = bajo[:n * 512].reshape(n, 512).mean(axis=1)
    grave = np.maximum(np.diff(nivel, prepend=nivel[:1]), 0)
    grave = np.pad(grave, (0, max(0, len(e) - n)))[:len(e)]
    grave = np.convolve(grave, [0.5, 1, 0.5], "same")    # ±12 ms de margen del baterista
    return bpm_grilla(e, SR / 512, grave=grave)


def partir_en_silencios(stems, musicales, drums, salida, argv, min_sil=1.2, min_parte=8.0):
    """Si un silencio de la batería separa partes con tempos distintos (HISTERIA Estaba aquí pensando,
    17/12: intro a 76 y el resto a 90, silencio de 15.1 a 17.4 s), corta todos los stems en el medio del
    silencio y pone cada parte a tempo por separado; todo queda en la misma carpeta («… parte N …bpm.flac»). Devuelve True si partió."""
    import shutil
    import subprocess
    import librosa
    mono = drums.mean(axis=1)
    e = suavizar(np.abs(mono), 50)
    # huecos sin golpes (la cola del último golpe puede seguir sonando: Estaba aquí pensando, 15.3→17.4 s);
    # se corta en el punto más callado del hueco
    ons = (librosa.onset.onset_detect(y=mono, sr=SR, hop_length=512, units="time") * SR).astype(int)
    if len(ons) < 2:
        return False
    cortes = [int(x + np.argmin(e[x:y])) for x, y in zip(ons[:-1], ons[1:]) if y - x > min_sil * SR]
    # solo cortes con música a los dos lados: el silencio del arranque o un golpe suelto no parten
    cortes = [c for c in cortes if c - ons[0] > min_parte * SR and ons[-1] - c > min_parte * SR]
    bordes = [0] + cortes + [len(mono)]
    partes = list(zip(bordes[:-1], bordes[1:]))
    if len(partes) < 2:
        return False
    bpms = []
    for x, y in partes:
        bpms.append(medir_bpm(mono[x:y]))
    # un break con el mismo tempo a los dos lados no parte (17/12: cortaba también en 99.8 s, 90 / 90)
    for i in range(len(partes) - 1, 0, -1):
        if max(bpms[i], bpms[i - 1]) / min(bpms[i], bpms[i - 1]) < 1.04:
            partes[i - 1] = (partes[i - 1][0], partes[i][1])
            del partes[i], cortes[i - 1], bpms[i]
    if len(partes) < 2:
        return False
    print("  el tempo cambia en un silencio: se corta en " +
          ", ".join(f"{c / SR:.1f} s" for c in cortes) + f" ({' / '.join(f'{b:.0f}' for b in bpms)} BPM)")
    tmp = salida / "_partes"
    for n, (x, y) in enumerate(partes, 1):
        d = tmp / str(n)
        d.mkdir(parents=True, exist_ok=True)
        for k in musicales:   # se copian las muestras tal cual, sin procesar
            try:
                datos, sr_k = sf.read(str(stems[k]), always_2d=True)
            except Exception:          # M4A, WMA, AAC
                datos, sr_k = cargar(stems[k]), SR
            r = sr_k / SR
            fin = int(y * r) if n < len(partes) else None   # la última parte llega hasta el final del stem
            tramo = datos[int(x * r):fin]
            if len(tramo):   # un stem que terminó antes no tiene nada en esta parte
                sf.write(str(d / f"{stems[k].stem}.flac"), tramo, sr_k, subtype="PCM_24")
        extra = [a for a in argv[1:] if a.startswith("--")] + ["--parte"]
        out = tmp / f"salida {n}"
        if subprocess.run([sys.executable, "-u", argv[0], str(d), str(out), "0"] + extra).returncode:
            shutil.rmtree(tmp, ignore_errors=True)
            raise SystemExit(f"No se pudo poner a tempo la parte {n} del tema.")
        for f in out.glob("*.flac"):   # Bruno 17/12: todo en una sola carpeta, sin subcarpetas
            pista, etiqueta = f.stem.rsplit(" ", 1)
            f.replace(salida / f"{pista} parte {n} {etiqueta}.flac")
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"Listo: {salida}")
    return True


def tempo_fijo(drums, bpm=None, tol_ms=25.0):
    """¿El tema ya va a tempo fijo? Devuelve (fijo, bpm)."""
    import librosa
    mono = drums.mean(axis=1)
    e = librosa.onset.onset_strength(y=mono, sr=SR, hop_length=512, fmax=250)   # n_mels por defecto: con 32 el pulso no se distingue (HISTERIA)
    if not bpm:
        bpm = medir_bpm(mono)
    _, b = librosa.beat.beat_track(onset_envelope=e, sr=SR, hop_length=512, bpm=bpm, tightness=400, units="time")
    i = np.arange(len(b))
    pend, base = np.polyfit(i, b, 1)
    res = np.abs(b - (pend * i + base)) * 1000
    medido = 60 / pend
    fijo = abs(medido / bpm - 1) < 0.01 and np.percentile(res, 95) < tol_ms
    if abs(medido / bpm - 1) < 0.01:   # el seguidor confirma: se queda su medida; si no, manda la grilla
        bpm = medido
    # entero solo si redondear no corre la grilla más de 20 ms de punta a punta: 90.12 como 90
    # llegaba 300 ms tarde al final de un tema de 4 minutos (25/12)
    dur = len(mono) / SR
    bpm = round(bpm) if abs(bpm / round(bpm) - 1) * dur < 0.02 else round(bpm, 2)
    return bool(fijo), float(bpm)


def cuadrar_pulso(stems, musicales, n_bateria, drums, bpm, n_comp, fase_forzada, salida, tema,
                  fuerza=0.6, vent=0.08, pre=0.010):
    """Método a mano de HISTERIA (15/12): el tema ya va a tempo fijo y solo hay que asentar el pulso.
    Cortes 10 ms antes del golpe más fuerte cerca de cada pulso, corridos al 60 % hacia la grilla; lo que
    hay entre pulsos (el balanceo) no se toca. El mismo mapa se aplica a todos los stems."""
    import librosa
    mono = drums.mean(axis=1)
    if not bpm:
        e2 = librosa.onset.onset_strength(y=mono, sr=SR, hop_length=512)
        bpm = round(float(np.atleast_1d(librosa.beat.beat_track(onset_envelope=e2, sr=SR, hop_length=512)[0])[0]), 2)
        print(f"  BPM detectado: {bpm:g}")
    T = 60.0 / bpm
    dur = len(mono) / SR
    env = librosa.onset.onset_strength(y=mono, sr=SR, hop_length=128)
    tenv = librosa.times_like(env, sr=SR, hop_length=128)
    ons = librosa.onset.onset_detect(onset_envelope=env, sr=SR, hop_length=128, units="time")
    fza = np.interp(ons, tenv, env)

    def golpe(g):
        k = np.flatnonzero(np.abs(ons - g) < vent)
        return ons[k[np.argmax(fza[k])]] if len(k) else None
    # fase del pulso: la que junta más energía de golpes, afinada con la mediana de los desvíos
    fases = np.arange(0, T, 0.002)
    off = fases[np.argmax([np.interp(np.arange(f, dur, T), tenv, env).sum() for f in fases])]
    d = [o - g for g in np.arange(off, dur, T) if (o := golpe(g)) is not None]
    off = (off + np.median(d)) % T
    if T - off < 0.03:   # el tema arranca justo en 0:00: ese es el primer pulso, no el siguiente
        off -= T
    grid = np.arange(off, dur, T)
    src, dst = [], []
    for g in grid:
        o = golpe(g)
        if o is not None and o > pre and (not src or o > src[-1] + 0.2):
            src.append(o); dst.append(o + fuerza * (g - o))
    src, dst = np.array(src), np.array(dst)
    if len(src) < 8:
        raise SystemExit("La batería casi no marca el pulso: no se puede cuadrar así.")
    err_a = np.abs(src - (off + T * np.round((src - off) / T))) * 1000
    err_d = np.abs(dst - (off + T * np.round((dst - off) / T))) * 1000

    # el 1: el que se pidió, o donde más cambia el bajo (en la cumbia el bombo pega igual en todos)
    fase = fase_forzada
    n_bajo = next((k for k in musicales if re.search(r"(?<![a-z])(bass|bajo)(?! ?drum)", k, re.I)), None)
    if fase is None and n_comp > 0 and n_bajo:
        b = cargar(stems[n_bajo]).mean(axis=1)
        cr = librosa.feature.chroma_stft(y=b[::2], sr=SR // 2, hop_length=512)
        tc = librosa.frames_to_time(np.arange(cr.shape[1]), sr=SR // 2, hop_length=512)
        B = np.array([cr[:, (tc >= g) & (tc < g + T)].mean(1) for g in grid[:-1]])
        B = B / (B.sum(1, keepdims=True) + 1e-9)
        nov = np.r_[0, np.abs(np.diff(B, axis=0)).sum(1)]
        fase = int(np.argmax([nov[i::n_comp].mean() for i in range(n_comp)]))
    fase = (fase or 0) % max(n_comp, 1)
    compas = T * max(n_comp, 1)
    relleno = (compas - (off + fase * T) % compas) % compas   # silencio al principio: el 1 cae en 0:00

    cs = np.r_[0.0, src - pre]
    cd = np.r_[0.0, dst - pre] + relleno
    cd[0] = 0.0

    def mapear(y, xf_s):
        xf = int(xf_s * SR)
        largo = int((cd[-1] + (len(y) / SR - cs[-1])) * SR) + 1
        out = np.zeros((largo, y.shape[1]), np.float32)
        for i in range(len(cs)):
            o = int(round(cd[i] * SR))
            if i == 0:
                a = int(round((cs[1] - cd[1]) * SR)); L = int(round(cd[1] * SR))
            else:
                a = int(round(cs[i] * SR))
                L = int(round((cd[i + 1] - cd[i]) * SR)) if i + 1 < len(cs) else len(y) - a
            seg = y[max(a, 0):a + L + xf].copy()
            if a < 0:
                seg = np.pad(seg, ((-a, 0), (0, 0)))
            seg = np.pad(seg, ((0, max(0, L + xf - len(seg))), (0, 0)))
            if i > 0:
                seg[:xf] *= np.linspace(0, 1, xf)[:, None]
            seg[L:] *= np.linspace(1, 0, len(seg) - L)[:, None]
            e = min(largo, o + len(seg)); out[o:e] += seg[:e - o]
        n_sobre = int((np.abs(out) > 1).sum())
        return np.clip(out, -1, 1), n_sobre    # el volumen no se toca: solo lo que ya pasaba de 1.0

    salida.mkdir(parents=True, exist_ok=True)
    etiqueta = f"{bpm:g}bpm"
    mezcla = None
    for k in musicales:
        y = drums if [k] == n_bateria else alargar(cargar(stems[k]), len(drums))
        y, n_sobre = mapear(y, 0.004 if k in n_bateria else 0.020)   # cruce largo en lo que sostiene notas
        if len(musicales) > 1:
            sf.write(str(salida / f"{nombre_pista(k)} {etiqueta}.flac"), y, SR, subtype="PCM_24")
        if mezcla is None:
            mezcla = np.zeros((len(y), 2), np.float32) + y[:, :2]   # pistas mono o estéreo
        else:
            mezcla = np.pad(mezcla, ((0, max(0, len(y) - len(mezcla))), (0, 0)))
            mezcla[:len(y)] += y[:, :2]
        print(f"  {k} listo" + (f" ({n_sobre} muestras ya pasaban del máximo)" if n_sobre else ""))
    pico = float(np.abs(mezcla).max())
    if pico > 0.999:
        mezcla *= 0.999 / pico
    sf.write(str(salida / f"Mezcla {etiqueta}.flac"), mezcla, SR, subtype="PCM_24")
    click_t = np.arange(0, len(mezcla) / SR, T)
    acentos = (np.arange(len(click_t)) % n_comp == 0) if n_comp > 0 else np.zeros(len(click_t), bool)
    sf.write(str(salida / f"Click {etiqueta}.flac"), generar_click(click_t, acentos, len(mezcla)), SR, subtype="PCM_24")
    etiquetar_bpm(salida, etiqueta, bpm)
    texto = (f"{tema} — {bpm:g} BPM, solo pulso (a mano)\n\n"
             f"Golpes en el pulso: {len(src)} de {len(grid)}\n"
             f"Antes: mediana {np.median(err_a):.1f} ms, 95 % {np.percentile(err_a, 95):.1f} ms\n"
             f"Después: mediana {np.median(err_d):.1f} ms, 95 % {np.percentile(err_d, 95):.1f} ms\n"
             f"El 1 del compás cae en 0:00 (silencio agregado al principio: {relleno:.2f} s).\n"
             f"Platillos y adornos quedan como se tocaron.\n")
    (salida / "REPORTE.txt").write_text(texto, encoding="utf-8")
    print(texto)
    print(f"Listo: {salida}")


NOMBRES_MOISES = {"drums": "Batería", "bass": "Bajo", "vocals": "Voz", "backing_vocals": "Coros",
                  "guitars": "Guitarras", "guitar": "Guitarra", "keys": "Teclas", "piano": "Piano",
                  "other": "Otros", "strings": "Cuerdas", "wind": "Vientos", "electric_guitar": "Guitarra eléctrica",
                  "acoustic_guitar": "Guitarra acústica", "synth": "Sintetizador"}


def nombre_pista(k):
    """Nombre en castellano para los stems de Moises; las pistas de una multipista quedan como vienen."""
    return NOMBRES_MOISES.get(k.lower(), k)


def reporte(log, verif):
    """Resumen en palabras de lo que se hizo, para leer sin abrir el log."""
    secs = [abs(v) for v in verif if v is not None]
    comp = {0: "solo pulso (sin acento)"}.get(log["compas"], f"{log['compas']} pulsos por compás")
    lineas = [
        f"{log['tema']} — {log['bpm']:g} BPM ({'detectado' if log['bpm_detectado'] else 'indicado'})",
        "",
        "Modo: " + {"seguir": "el audio quedó igual al original; el click y el mapa de tempo siguen sus variaciones",
                    "estudio": "el tema ya estaba a click; solo se desplazó, el audio no se estiró"}.get(
                        log["modo"], "se estiró tiempo a tiempo para dejarlo a tempo fijo"),
        f"Click: {comp}",
        "Precisión: " + (f"la batería cae a ±{max(secs):.1f} ms del click en la peor sección"
                         if secs else "no hubo batería para medirla"),
        "Enderezar todo: " + ("sí, también lo que subía o bajaba" if log["todo_a_tempo"]
                              else "no; los tramos libres quedan naturales y el click los sigue"),
        f"La música empieza en {log['inicio_musica_salida_s']:.2f} s",
        "",
        "Avisos:" if log["avisos"] else "Sin avisos.",
        *[f"- {a}" for a in log["avisos"]],
        "",
    ]
    if log["modo"] == "seguir":
        lineas += [
            "En Studio One: arrastrar los audios al compás 1 y después arrastrar",
            f"'Tempo {log['bpm']:g}bpm.mid' desde el navegador ENCIMA de la pista de tempo (no al arreglo):",
            "así la grilla y el metrónomo siguen al tema. En las pistas de audio, Tempo = 'No seguir'",
            "para que no se estiren.",
        ]
    else:
        lineas += [
            f"En Studio One: tempo {log['bpm']:g} BPM y arrastrar todo al compás 1.",
        ]
    return "\n".join(lineas) + "\n"


if __name__ == "__main__":
    main()
