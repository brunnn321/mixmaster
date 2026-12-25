"""La pantalla única de punta a punta, con audio sintético y todo en una carpeta temporal:
carga, master V3, dos masters que no se pisan, cancelar, votar y quitar el voto.

    python tests/test_estudio.py [carpeta_para_capturas]
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

if len(sys.argv) < 2:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
import soundfile as sf

tmp = Path(tempfile.mkdtemp(prefix="estudio_"))
from mixmaster import app_paths, learning, settings as st
learning.APRENDIZAJE_JSON = tmp / "aprendizaje.json"
st.SETTINGS_FILE = tmp / "settings.json"
st.SETTINGS_FILE.write_text(json.dumps({"ruta_proyectos": str(tmp / "p"), "cadena": "v3",
                                        "genero_activo": "grunge", "primera_ejecucion": False}))
sr = 48000
t = np.arange(sr * 14) / sr
r = np.random.default_rng(1)
golpe = np.exp(-((t % 0.5) * 18))
x = sum(np.sin(2 * np.pi * f * t) * a for f, a in ((55, .12), (220, .08), (440, .05), (1320, .02)))
x += golpe * np.sin(2 * np.pi * 60 * t) * .4 + golpe * r.standard_normal(len(t)) * .06
wav = tmp / "Tema de prueba.wav"
sf.write(wav, np.stack([x, x * .9 + .01 * r.standard_normal(len(t))], 1) * .6, sr)

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QApplication
QCoreApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
app = QApplication(sys.argv[:1])
from mixmaster.ui.estudio_web import EstudioWeb, etiqueta_version
from mixmaster.ui.main_window import MainWindow
MainWindow._preguntar_tipo_audio = lambda self, a: "musica"

assert etiqueta_version("master_v02R1_a_b_-9.5LUFS_cadenaV3_2.wav") == {"n": "v02R1 (2)", "d": "−9,5 · V3"}


def esperar(cond, seg=90):
    fin = time.time() + seg
    while time.time() < fin:
        app.processEvents()
        if cond():
            return
        time.sleep(.01)
    raise AssertionError("tiempo agotado")


def js(codigo):
    caja = []
    v.vista.page().runJavaScript(codigo, lambda r: caja.append(r))
    esperar(lambda: caja, 20)
    return caja[0]


def foto(nombre):
    if len(sys.argv) > 1:
        fin = time.time() + 1
        esperar(lambda: time.time() > fin)
        v.grab().save(str(Path(sys.argv[1]) / f"{nombre}.png"))


v = EstudioWeb(st.Settings())
errores = []
v.vista.page().javaScriptConsoleMessage = lambda n, m, l, f: errores.append(f"{l}: {m}")
v.resize(1920, 1040)
v.setAttribute(Qt.WA_ShowWithoutActivating)
v.show()
esperar(lambda: js("!!S"))
foto("vacia")
v._cargar_rutas([str(wav)])
esperar(lambda: js("!!B[0]"))
assert js("P[0].onda.length") == 1200

js("hacer(()=>poner(K[0],2)); 0")                      # perilla: se guarda sola y se deshace
esperar(lambda: v.clasica.proyecto.leer_config().get("estudio", {}).get("k", {}).get("brillo") == 2)
js("desh(); 0")
esperar(lambda: v.clasica.proyecto.leer_config()["estudio"]["k"]["brillo"] == 0)

esperar(lambda: js("!$('master').disabled"))
js("$('master').click(); 0")
esperar(lambda: v.trabajando)
v.cancelar()
esperar(lambda: not v.trabajando)
esperar(lambda: js("$('canc').hidden"))
assert not v._versiones(), "cancelar no debe dejar archivos"

for n in (1, 2):
    esperar(lambda: js("!$('master').disabled"))
    js("$('master').click(); 0")
    esperar(lambda: len(v._versiones()) == n and not v.trabajando)
esperar(lambda: js("S.versiones.length==2 && !!B[1] && fu==1"))
assert "_cadenaV3" in v._versiones()[0].name

# suena de verdad: el tiempo corre y las agujas y la vista previa siguen al sonido (en silencio)
js("sale.disconnect(ac.destination); play(); 0")
ang = "+$('vl').style.transform.slice(7,-4)"
esperar(lambda: js("son && ahora()>0.6"))
vistos = []
esperar(lambda: vistos.append(js(ang)) or (max(vistos) > -15 and max(vistos) - min(vistos) > 1), 8)
foto("sonando")
js("hacer(()=>{poner(K[0],3);poner(K[1],-2);poner(K[2],1)}); 0")
esperar(lambda: js("Math.abs(fil[1].gain.value-3)<.1 && Math.abs(fil[0].gain.value+2)<.1"))
js("fuente(0); 0")                                     # mezcla y master cambian sin parar
assert js("son && fu==0")
js("fuente(1); play(); 0")
assert js("!son") and js(ang) is not None
esperar(lambda: js("!$('master').disabled"))
js("$('master').click(); 0")                           # las perillas llegan al master
esperar(lambda: len(v._versiones()) == 3 and not v.trabajando)
esperar(lambda: js("S.versiones.length==3 && V().votable"))
assert js("JSON.stringify(V().revision)") == json.dumps({"brillo_db": 3, "grave_db": -2, "volumen_lu": 1}, separators=(",", ":")), js("JSON.stringify([ver,E,S.versiones])")
res = [d["resumen"]["lufs_final"] for d in v.clasica.proyecto.leer_config()["versiones"].values()]
assert abs(res[2] - res[0] - 1) < .4, res

js("$('no').click(); 0")
esperar(lambda: js("V().voto") == 2)
js("$('si').click(); 0")                               # cambiar de idea: queda un solo voto
esperar(lambda: js("V().voto") == 1)
g = json.loads(learning.APRENDIZAJE_JSON.read_text(encoding="utf-8"))["grunge"]
assert len(g["aprobados"]) == 1 and not g.get("rechazados")
foto("con_master")
js("$('si').click(); 0")
esperar(lambda: js("V().voto") == 0)
assert not json.loads(learning.APRENDIZAJE_JSON.read_text(encoding="utf-8"))["grunge"]["aprobados"]

# otra canción con el mismo nombre: proyecto propio; volver a la primera reabre el suyo
raiz = v.clasica.proyecto.root
otra = tmp / "otra" / wav.name
otra.parent.mkdir()
otra.write_bytes(wav.read_bytes())
v._cargar_rutas([str(otra)])
assert v.clasica.proyecto.root != raiz and not v._versiones()
v._cargar_rutas([str(wav)])
assert v.clasica.proyecto.root == raiz and len(v._versiones()) == 3

v.abrir_herramienta("clasica")                         # cerrar la ventana anterior no cierra la app
v.clasica.close()
assert v.isVisible() and not v.clasica.isVisible()
assert not errores, errores

# el motor nunca pisa un master, aunque le pidan el mismo nombre
from mixmaster.processing import masterizar
from mixmaster.ui.main_window import config_cadena
cfg = config_cadena("v3", "grunge")
a, b = (masterizar(wav, None, -12.0, tmp / "m", tmp / "m", cfg=cfg)["wav"] for _ in range(2))
assert a != b and Path(a).exists() and Path(b).exists()

v.close()
print("OK pantalla única", flush=True)
os._exit(0)     # sin esperar el cartel de cierre
