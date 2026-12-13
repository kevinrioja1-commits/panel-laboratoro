r"""Prueba SIN EQUIPOS (17-nov-2026, banco de mejoras): plan_bloques.agrupar pasa una lista de etapas a bloques
y al desplegar los bloques salen EXACTAMENTE las mismas etapas. Recorre todos los planes de una carpeta _planes.
Uso: python prueba_agrupar_bloques.py <carpeta _planes>
"""
import glob, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import plan_bloques as B

carpeta = sys.argv[1]
agrupados = iguales = sin = 0
for f in sorted(glob.glob(os.path.join(carpeta, "*.json"))):
    p = json.load(open(f, encoding="utf-8"))
    et = p.get("etapas")
    if not et:
        continue
    b = B.agrupar(et)
    if b is None:
        sin += 1
        print(f"  sin repetición ({len(et):3d} etapas): {os.path.basename(f)}")
        continue
    agrupados += 1
    ok = B.desplegar({"bloques": b})["etapas"] == et
    iguales += ok
    rep = next(x for x in b if "repetir" in x)
    print(("OK   " if ok else "FALLO") + f" {len(et):3d} etapas -> {len(b)} bloques, {len(rep['pasos'])} pasos x {len(B.valores(rep['repetir']))} vueltas: {os.path.basename(f)}")
print(f"{agrupados} agrupados, {iguales} idénticos al desplegar, {sin} sin repetición")
print("FIN" if agrupados == iguales and agrupados else "ERROR")
