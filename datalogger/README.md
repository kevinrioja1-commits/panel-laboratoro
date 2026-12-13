# Datalogger continuo con el osciloscopio R&S MXO34 (modo Roll)

Herramienta: `datalogger.py` (uso: `python datalogger.py --help`). Lectura de registros: `from datalogger import cargar`.

**Toda la documentación está en `C:\Proyectos Local\Osciloscopio\Contexto Claude\datalogger\`:**
- `README.md`: uso, funcionamiento y base analítica.
- `ANALISIS_datalogger_roll.md`: mediciones y límites.
- `LEEME_RECUPERACION.md`: todo lo necesario para volver a usarlo desde cero.

Para registros largos de señales lentas o medias. **No sirve para conmutaciones.**

## Mejoras en estudio (13-dic-2026)

Cómo funciona el empalme, el margen de la ventana, las ideas de mejora y su plan de pruebas están en `docs\MEJORAS_DATALOGGER.md`. La primera prueba, D1 (perfil del ciclo: cuánto tarda la lectura, el empalme y la escritura, y qué margen real hay), está en `pruebas_mejora.py` y registrada en `pruebas\pendientes.json` (id `datalogger_d1_perfil_ciclo`): `python pruebas\lanzar_pendientes.py --solo datalogger_d1_perfil_ciclo`. Mide `datalogger.py` sin modificarlo.

## Cambio 2026-11-10: `.parar` en uso y conversión desde el principio

En el ensayo del LED (SMART RADIANT) no se pudo borrar `osc.h5.parar` (WinError 32, abierto por otro proceso) y esa excepción se saltó el cierre. Los datos quedaron completos, pero el fichero se quedó sin conversión a V y sin hora de inicio (después se reparó a mano; el original es `osc.h5.original_incompleto`).

- `quitar_parar()`: si el fichero está en uso, avisa y sigue en vez de cortar. Durante el registro se intenta una sola vez y los reintentos (3 s) se hacen **después** de cerrar: esperar antes del STOP deja avanzar la ventana Roll y el cierre ya no empalma.
- `leer_conversion()`: lee escala, offset y posición de cada canal al empezar (antes solo con `--vivo`) y las guarda en el `.h5` desde el principio: `ganancia_V`, `offset_V`, `escala_V_div`, `offset_cfg_V`, `posicion_div` y `conversion_ref`. Al cerrar bien se sustituyen por el polyfit (`conversion_ref` = polyfit). Si la señal es constante, se conserva la de la config en vez de poner NaN.
- Si el registro se corta, `cerrar_si_abierto` calcula también `inicio_unix` con las lecturas hechas.
- Prueba sin osciloscopio: `prueba_parar_bloqueado.py` (11 OK). Está en `pendientes.json` como regresión; falta comprobarlo con el MXO real (`manual_datalogger_conversion_al_empezar`).
