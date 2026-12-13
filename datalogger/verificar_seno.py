"""Uso: python verificar_seno.py <fichero.h5> <Hz del seno> [s por bloque]

Continuidad con un seno de periodo largo (C2) y coherencia entre canales.

1. Quita la red: media cada 20 ms (un ciclo de 50 Hz).
2. Ajusta un seno global (frecuencia, amplitud, fase, offset).
3. En bloques de B s estima solo el desplazamiento temporal frente al modelo.
   Una perdida o duplicacion de N muestras desplaza los bloques posteriores
   N/sr: aparece un escalon. Con periodo de 10 s no hay punto ciego por
   debajo de 10 s.
4. Inyecta perdidas artificiales para medir que tamano se detecta.
"""
import sys

import h5py
import numpy as np

sys.path.insert(0, r"C:\Proyectos Local\_HERRAMIENTAS\Osciloscopio_datalogger")
from datalogger import cargar  # noqa: E402

ruta = sys.argv[1]
F0 = float(sys.argv[2]) if len(sys.argv) > 2 else 0.1  # Hz del seno
B = float(sys.argv[3]) if len(sys.argv) > 3 else 5.0   # s por bloque
with h5py.File(ruta, "r") as f:
    print("atributos:", {k: f.attrs[k] for k in ("duracion_registro_s", "empalmes_ambiguos", "ciclo_max_s")})
    for c in ("C1", "C2"):
        print(f"  {c}: {f[c].shape[0]} muestras, desfase {f[c].attrs['desfase_muestras']}, "
              f"huecos {list(f[c].attrs['huecos_en_muestra'])}")
t, v = cargar(ruta, canales=["C2"])
y_raw = v["C2"].astype(float)
sr = 1 / (t[1] - t[0])
n20 = int(round(0.02 * sr))


def filtrar(y):
    L = len(y) // n20 * n20
    return y[:L].reshape(-1, n20).mean(1)


def ajustar(tm, m):
    mejor = None
    for f in np.linspace(F0 * 0.999, F0 * 1.001, 401):
        w = 2 * np.pi * f
        M = np.column_stack([np.sin(w * tm), np.cos(w * tm), np.ones_like(tm)])
        p, *_ = np.linalg.lstsq(M, m, rcond=None)
        r = np.sqrt(np.mean((m - M @ p) ** 2))
        if mejor is None or r < mejor[-1]:
            mejor = (f, *p, r)
    return mejor


def desplazamientos(m, f, a, b, c):
    tm = (np.arange(len(m)) + 0.5) * n20 / sr
    w = 2 * np.pi * f
    nb = int(B * sr / n20)
    out = []
    for i in range(0, len(m) - nb + 1, nb):
        tt, yy = tm[i:i + nb], m[i:i + nb]
        d = 0.0
        for _ in range(3):
            mod = a * np.sin(w * (tt - d)) + b * np.cos(w * (tt - d)) + c
            dmod = -w * (a * np.cos(w * (tt - d)) - b * np.sin(w * (tt - d)))
            d += np.sum((yy - mod) * dmod) / np.sum(dmod * dmod)
        out.append(d)
    return np.array(out)


m = filtrar(y_raw)
tm = (np.arange(len(m)) + 0.5) * n20 / sr
f, a, b, c, rms = ajustar(tm, m)
print(f"\nC2 sin red: seno {f:.6f} Hz, {2 * np.hypot(a, b):.4f} Vpp, offset {c * 1e3:.2f} mV, "
      f"residuo rms {rms * 1e3:.2f} mV")
d = desplazamientos(m, f, a, b, c)
paso = np.diff(d)
print(f"desplazamiento por bloque de {B:g} s (us): {np.round(d * 1e6, 0)}")
print(f"mayor salto entre bloques: {np.abs(paso).max() * 1e6:.0f} us   (1 muestra = {1e6 / sr:.0f} us)")
sig = np.std(paso)
umbral = max(5 * sig, 1e-6)

print(f"\nSensibilidad (perdidas artificiales a mitad de registro; umbral 5 sigma = {umbral * 1e6:.0f} us):")
for n in (10, 30, 50, 100, 200, 1000, 10000, 100000):
    y2 = np.delete(y_raw, np.arange(len(y_raw) // 2, len(y_raw) // 2 + n))
    d2 = desplazamientos(filtrar(y2), f, a, b, c)
    s = np.abs(np.diff(d2)).max()
    print(f"  quitar {n:>6} muestras ({n / sr * 1e3:8.2f} ms): mayor salto {s * 1e6:9.0f} us -> "
          f"{'DETECTADO' if s > umbral else 'no se ve'}")
