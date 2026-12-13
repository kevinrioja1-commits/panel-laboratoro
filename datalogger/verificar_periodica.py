"""Verifica la continuidad de un registro con una senal periodica conocida.

Detecta los flancos de subida (con interpolacion lineal entre muestras),
ajusta una recta tiempo = t0 + n * periodo y mira el residuo de cada flanco.
Si en algun punto se perdiera o duplicara aunque sea una muestra, todos los
flancos posteriores quedarian desplazados ese tiempo: aparece un escalon.

Uso: python verificar_periodica.py <fichero.h5> [canal C1]
"""
import sys

import numpy as np

from datalogger import cargar

ruta = sys.argv[1]
canal = sys.argv[2] if len(sys.argv) > 2 else "C1"
t, v = cargar(ruta, canales=[canal])
x = v[canal]
sr = 1 / (t[1] - t[0])
umbral = (np.percentile(x, 5) + np.percentile(x, 95)) / 2
i = np.flatnonzero((x[:-1] < umbral) & (x[1:] >= umbral))
# instante del cruce, interpolado entre las dos muestras
tf = t[i] + (umbral - x[i]) / (x[i + 1] - x[i]) / sr
per_aprox = np.median(np.diff(tf))
n = np.round((tf - tf[0]) / per_aprox)          # numero de periodo de cada flanco
saltos = np.flatnonzero(np.diff(n) != 1)        # flancos que faltan o sobran
p = np.polyfit(n, tf, 1)
res = tf - np.polyval(p, n)
paso = np.diff(res)
print(f"{canal}: {len(t) / sr:.2f} s, {len(tf)} flancos de subida")
print(f"  niveles: {np.percentile(x, 5):.3f} V / {np.percentile(x, 95):.3f} V (umbral {umbral:.3f} V)")
print(f"  periodo {p[0] * 1e6:.4f} us -> {1 / p[0]:.4f} Hz")
print(f"  flancos fuera de secuencia: {len(saltos)}")
print(f"  residuo de los flancos respecto a la recta: max {np.abs(res).max() * 1e9:.0f} ns, "
      f"rms {res.std() * 1e9:.0f} ns (1 muestra = {1e9 / sr:.0f} ns)")
print(f"  mayor salto entre flancos consecutivos: {np.abs(paso).max() * 1e9:.0f} ns")
print("  CONTINUO: ningun salto de una muestra o mas" if np.abs(paso).max() < 0.5 / sr and not len(saltos)
      else "  REVISAR: hay saltos de al menos media muestra")
