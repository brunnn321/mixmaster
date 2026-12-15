# Resumen de la biblioteca — 21/11/2026 19:50

**196 temas analizados.** Detalle completo de cada uno en `analisis.jsonl`.

## 1. Dónde se equivoca la app

### Zonas: ¿cuántos masters profesionales marcaría como problema?
Un master profesional casi nunca debería saltar (lo esperable es menos del 5 %). Si una zona salta mucho, su norma está mal calibrada.

| Zona | Saltan | Norma actual (media ± desvío) | Norma medida en tu biblioteca | Veredicto |
|---|---|---|---|---|
| retumbe | 3 % | +4.2 ± 3.0 | +3.7 ± 4.5 | bien |
| embarrado | 9 % | -0.5 ± 1.9 | +0.6 ± 2.0 | revisar |
| encajonado | 8 % | -0.3 ± 1.5 | +0.4 ± 1.8 | revisar |
| aspero | 5 % | +3.2 ± 2.2 | +2.3 ± 3.2 | bien |
| sibilante | 3 % | +0.6 ± 1.7 | +0.3 ± 2.3 | bien |

### Control de calidad: falsas alarmas en masters profesionales
Lo esperable en música publicada es verde casi siempre.

| Chequeo | Verde | Aviso | Mal |
|---|---|---|---|
| Mono | 86 % | 14 % | 0 % |
| Fase | 91 % | 9 % | 0 % |
| Saturación | 36 % | 16 % | 48 % |
| Pico real | 3 % | 0 % | 97 % |
| Clics | 84 % | 13 % | 3 % |
| Silencio inicial | 81 % | 19 % | 0 % |
| Balance | 21 % | 79 % | 0 % |

### Volumen y dinámica reales (mediana, del 10 % al 90 %)

- **Volumen:** -11.1 LUFS (de -14.5 a -8.7)
- **Crest (dinámica):** 13.7 dB (de 11.3 a 17.2)
- **Pico real:** 0.4 dBTP (de -0.4 a 1.4)
- **Correlación estéreo:** 0.8  (de 0.5 a 0.9)
- La app usa por defecto: −10,5 LUFS (tu zona aprobada), techo −1 dBTP y crest objetivo ~10 dB.

## 2. Por género (o carpeta, si no tiene género)

| Carpeta | Temas | LUFS | Crest | Pico | Correl. | Retumbe | Barro | Encajonado | Aspereza | Sibilancia |
|---|---|---|---|---|---|---|---|---|---|---|
| math rock | 55 | -10.0 | 12.5 | 0.4 | 0.8 | +4.6 | +0.3 | +0.5 | +3.0 | +0.1 |
| funk | 32 | -11.5 | 13.6 | 0.3 | 0.8 | +6.0 | +0.2 | +1.1 | +0.4 | +0.2 |
| jazz | 30 | -14.9 | 18.1 | 0.3 | 0.6 | +0.8 | +0.9 | +1.4 | -0.4 | -0.2 |
| prog | 27 | -9.9 | 12.9 | 0.4 | 0.7 | +7.1 | -0.8 | -0.2 | +2.3 | +1.1 |
| (sin carpeta) | 16 | -12.2 | 14.2 | -0.1 | 1.0 | -0.8 | +3.0 | -1.7 | +5.7 | -0.6 |
| fusion | 16 | -10.0 | 14.0 | 1.9 | 0.8 | +1.8 | +0.6 | -0.9 | +4.0 | -1.0 |
| jazz fusion | 15 | -11.3 | 14.2 | 0.5 | 0.8 | +5.8 | +0.7 | +0.5 | +2.5 | -0.8 |
| Work 1 - Kazuki Isogai | 5 | -8.9 | 11.5 | 0.5 | 0.7 | +6.2 | +0.8 | +2.7 | +1.8 | +1.9 |

---
Normas sugeridas guardadas en `normas_sugeridas.json` (no se aplican solas: se revisan juntas antes de cambiar la app).