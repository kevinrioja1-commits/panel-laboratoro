"""Pruebas de robustez sin tocar el osciloscopio, con el registro real del 2026-10-29.

A. Empalme: se simulan lecturas sucesivas de la ventana sobre los datos reales
   (avance variable, como el ciclo real) y se reconstruye con empalme().
   A1 sin huecos -> debe reconstruir bit a bit.
   A2 una lectura llega tarde (avance > ventana) -> debe marcar hueco.
   A3 senal periodica SIN ruido (cuadrada sintetica) -> mide si elige mal el
      desfase cuando la estimacion de tiempo del PC se equivoca.
B. Verificador de flancos: se quitan/duplican N muestras en mitad del registro
   y se ejecuta verificar_periodica.py sobre la copia.
C. Duracion de datos frente a reloj del PC.
"""
import shutil
import subprocess
import sys
from pathlib import Path

import h5py
import numpy as np

HERR = Path(r"C:\Proyectos Local\_HERRAMIENTAS\Osciloscopio_datalogger")
sys.path.insert(0, str(HERR))
from datalogger import empalme  # noqa: E402

ORIG = Path(r"C:\Proyectos Local\Osciloscopio\PR00702-SUNWELD\datalogger_20261029_085412.h5")
AQUI = Path(__file__).parent
rng = np.random.default_rng(1)

with h5py.File(ORIG, "r") as f:
    x = f["C1"][:]
    W = int(f.attrs["ventana_puntos"])
    sr = float(f.attrs["srate"])
    dur_reloj = float(f.attrs["duracion_registro_s"])


def reconstruir(datos, avances, error_estim=0.0):
    """Simula el bucle del datalogger. avances: muestras nuevas entre lecturas."""
    fin = W
    ult = datos[:W]
    salida = [ult]
    huecos = ambiguos = 0
    for av in avances:
        fin += av
        if fin > len(datos):
            break
        d = datos[fin - W:fin]
        estim = av + error_estim * rng.standard_normal()
        pos, nv = empalme(ult, d, estim)
        if pos is None:
            huecos += 1
            salida.append(d)
        else:
            ambiguos += nv > 1
            salida.append(d[pos:])
        ult = d
    return np.concatenate(salida), fin, huecos, ambiguos


print("=== A. Empalme ===")
av = rng.integers(5000, 9000, 400)                      # ciclo real 0,05-0,09 s
r, fin, h, a = reconstruir(x, av)
print(f"A1 sin huecos: {len(r)} muestras, identica al original: {np.array_equal(r, x[:fin])}, "
      f"huecos {h}, ambiguos {a}")

av2 = av.copy()
av2[100] = W + 5000                                     # una lectura llega tarde
r, fin, h, a = reconstruir(x, av2)
print(f"A2 lectura tarde (avance {W + 5000} > ventana {W}): huecos detectados {h} (esperado 1)")

per = 100                                               # cuadrada sintetica sin ruido
cuad = np.where((np.arange(len(x)) % per) < per // 2, 5000, -300).astype("i2")
for err_ms in (0.1, 1, 5, 20):
    r, fin, h, a = reconstruir(cuad, av, error_estim=err_ms * 1e-3 * sr)
    malos = len(r) != fin
    print(f"A3 cuadrada sin ruido, error de tiempo del PC {err_ms:>4} ms: ambiguos {a}, "
          f"longitud correcta: {not malos} ({len(r) - fin:+d} muestras)")

print("\n=== B. Verificador de flancos ===")
mitad = len(x) // 2
casos = [("quitar 1 muestra", -1), ("quitar 10", -10), ("quitar 99", -99),
         ("quitar 100 (= 1 periodo exacto)", -100), ("quitar 101", -101),
         ("quitar 1000 (= 10 periodos)", -1000), ("duplicar 1 muestra", +1),
         ("duplicar 100 (= 1 periodo)", +100)]
for nombre, n in casos:
    y = np.delete(x, np.arange(mitad, mitad - n)) if n < 0 else np.insert(x, mitad, x[mitad:mitad + n])
    dst = AQUI / "copia.h5"
    shutil.copy(ORIG, dst)
    with h5py.File(dst, "a") as f:
        at = dict(f["C1"].attrs)
        del f["C1"]
        f.create_dataset("C1", data=y)
        f["C1"].attrs.update(at)
    out = subprocess.run([sys.executable, str(HERR / "verificar_periodica.py"), str(dst), "C1"],
                         capture_output=True, text=True, cwd=HERR).stdout
    veredicto = [l.strip() for l in out.splitlines() if "CONTINUO" in l or "REVISAR" in l][0]
    salto = [l.strip() for l in out.splitlines() if "mayor salto" in l][0]
    print(f"B {nombre:<34} -> {veredicto[:9]:<9} ({salto})")
(AQUI / "copia.h5").unlink()

print("\n=== C. Duracion de datos frente al reloj del PC ===")
dur_datos = len(x) / sr
print(f"datos {dur_datos:.3f} s = ventana inicial {W / sr:.3f} s + reloj {dur_reloj:.3f} s "
      f"-> diferencia {dur_datos - W / sr - dur_reloj:+.3f} s")
