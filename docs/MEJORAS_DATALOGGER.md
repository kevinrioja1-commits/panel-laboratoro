# Mejoras del datalogger: comprensión, ideas y plan de pruebas

Repositorio panel-laboratoro. Herramienta: `datalogger/datalogger.py` (R&S MXO34 en modo Roll).
Documento vivo, abierto el 13-dic-2026. Tiene cuatro partes, separadas a propósito:

- **Parte A. Comprensión del funcionamiento.** Cómo trabaja hoy el datalogger, contrastado con el código. Sin propuestas.
- **Parte B. Ideas de mejora.** Propuestas de Claude, con el estado de cada una.
- **Parte C. Pendientes.**
- **Parte D. Plan de pruebas.** Qué prueba responde a cada idea, y cómo se lanza.

Las pruebas se registran en `pruebas/pendientes.json` (norma del 4-nov: todo cambio deja su prueba automática) y se lanzan con `python pruebas\lanzar_pendientes.py`.

---

## Parte A. Comprensión del funcionamiento

Todo lo de esta parte describe cómo trabaja hoy `datalogger.py`. Sale de leer el código (13-dic-2026); no se ha medido contra el osciloscopio.

### A0. Punto de partida

- Hasta ahora el criterio que se manejaba en el panel era: el muestreo tiene que ser un divisor exacto de 5 GSa/s, y si el empalme es dudoso se marca como ambiguo.
- No se conocía el resto de la lógica: cómo se rellena el registro foto a foto, cuánto margen hay con una ventana y un muestreo dados, ni por qué la ventana se dimensiona como se dimensiona.

### A1. Qué problema resuelve

Registrar durante horas señales lentas o medias (kSa/s a pocos MSa/s) con el MXO34 sin perder muestras. No sirve para analizar conmutaciones.

### A2. Modo Roll: la cinta

- Un osciloscopio normal dispara, captura una ventana, se para y la muestra. Entre capturas hay tiempos muertos.
- En modo Roll no hay disparo: la señal entra continuamente y el osciloscopio guarda siempre las últimas n muestras, como una cinta que avanza.
- Por eso el datalogger usa Roll: la adquisición nunca se detiene a re-armarse.

### A3. La foto

- Cada lectura es una foto de la cinta: siempre la ventana entera, las últimas n muestras de ese canal.
- Leer no detiene la adquisición. Mientras el PC lee, la cinta sigue avanzando.
- Entre una foto y la siguiente la cinta avanza una cantidad de muestras que depende de lo que tarda el ciclo de lectura.

### A4. El solape y la huella

- Como la cinta ha avanzado poco, el final de la foto anterior reaparece en la foto nueva, un poco más hacia el principio. Ese trozo común es el solape.
- Para localizarlo, el programa toma las últimas 64 muestras de la foto anterior (la huella) y las busca en la nueva.
- Después comprueba que todo el solape, no solo las 64, es idéntico bit a bit. Si lo es, las dos fotos encajan y no falta ni sobra nada entre ellas.
- Solo se guarda lo que viene después del solape, así no hay muestras repetidas.

### A5. Por qué la ventana debe ser mayor que lo que avanza la cinta

- Lo que tiene que ser menor que la ventana es el avance entre dos fotos, no la foto.
- Ejemplo: ventana de 1000 muestras. Si entre fotos entran 400, la foto nueva trae 600 viejas (solape) y 400 nuevas: todo encaja.
- Si entran 1200, la foto nueva son 1000 muestras todas nuevas: no hay solape y las 200 muestras que quedaron en medio se perdieron para siempre.
- Por eso la ventana se dimensiona para ser al menos 1,5 veces el ciclo de lectura. Es un margen: si un ciclo se alarga por culpa del PC, todavía queda solape. Si baja de 1,2 veces, el programa avisa durante el registro.

### A6. Si no hay solape: hueco

- Si no se encuentra el solape, el programa anota la posición en `huecos_en_muestra` y guarda la ventana nueva entera.
- Los datos que siguen son correctos, pero la cantidad perdida es desconocida. Como el tiempo de cada muestra se calcula con el índice, todo lo posterior queda adelantado en el tiempo lo que se perdió.
- Un hueco real siempre se detecta: sin solape no hay empalme.

### A7. Empalme único y empalme ambiguo

- Con una señal que tiene ruido, cada tramo de 64 muestras es distinto de los demás, y la huella aparece en un solo sitio. El empalme es único y queda demostrado.
- Con una señal plana (una continua perfecta o una señal recortada) todas las muestras valen lo mismo y la huella encaja en muchos sitios. Con una señal periódica sin ruido, encaja una vez por periodo.
- Entonces hay dos o más posiciones válidas. El programa elige la más cercana al avance esperado según el reloj del PC y cuenta el caso en `empalmes_ambiguos`.
- Si el reloj del PC se equivoca en un periodo o más, puede perder o repetir muestras sin que nada lo delate. Es el único punto donde la garantía pasa de demostración a estimación.
- Si `empalmes_ambiguos` vale 0, todos los empalmes de ese registro fueron únicos.

### A8. Cómo se asigna el tiempo

- No hay marca de tiempo por muestra. La hora de una muestra es `inicio_unix + índice / muestreo`.
- `inicio_unix` sale de la mediana de las horas del PC de todas las lecturas (menos la primera). Se guarda también su dispersión (`inicio_dispersion_s`).
- Mientras no haya huecos, el desfase a lo largo del tiempo depende solo del reloj interno del osciloscopio frente al del PC.

### A9. Qué mide el reloj del PC y qué es el tiempo de guardado

- La hora que se usa para el inicio (`t_pc`) se toma justo antes de pedir la lectura.
- El avance esperado entre fotos se mide con otro reloj (`perf_counter`), tomado justo al terminar la lectura, antes de empalmar y de escribir en el fichero.
- La escritura en disco no entra en esas dos medidas, pero sí alarga el ciclo completo. `ciclo_max_s` mide el ciclo entero: lectura, empalme y escritura de todos los canales, sin separarlos.
- El jitter del PC es de milisegundos. Una muestra dura microsegundos o menos, así que el reloj del PC no puede detectar la pérdida de una sola muestra. Sí distingue un candidato de empalme desplazado un periodo, si el periodo es grande frente al jitter.

### A10. Qué queda en el .h5 para auditar

- `huecos_en_muestra` (por canal) y `empalmes_ambiguos`.
- `ciclo_max_s` y `ciclos`, para ver cuánto margen hubo.
- `duracion_registro_s` (reloj del PC), `srate`, `srate_pedido`, `inicio_unix`, `inicio_dispersion_s`.
- `ganancia_V` y `offset_V` por canal, y `desfase_muestras` para alinear canales.
- No se guarda la hora del PC de cada lectura, solo la mediana.

### A11. Cómo comprobar un registro

1. `huecos` = 0 y `empalmes_ambiguos` = 0. Con señal con ruido, esto demuestra continuidad.
2. `ciclo_max_s` con al menos un 50 % de margen respecto a la ventana.
3. Comparar `duracion_registro_s` con muestras / `srate` para estimar la deriva.
4. Con una señal periódica conocida, `datalogger\verificar_periodica.py` detecta un escalón por una sola muestra perdida.

### A12. Límites del método actual

1. Señal plana o periódica sin ruido: empalme ambiguo (A7).
2. Un hueco desplaza el tiempo de todo lo posterior (A6).
3. La deriva a horas vista depende del reloj del osciloscopio (A8).
4. No se puede auditar a posteriori el avance real entre fotos, porque no se guardan las horas por lectura (A10).

### A13. Cuánto margen hay con una ventana y un muestreo dados

- Cuántas muestras nuevas entran entre dos fotos no se elige: lo decide el tiempo. Son el tiempo entre las dos lecturas multiplicado por el muestreo.
- La ventana sí se elige: es un tamaño fijo de n muestras. El solape es la ventana menos las muestras nuevas. El registro crece solo con las muestras nuevas de cada foto.
- El margen se calcula con tres números:
    1. Duración de la ventana = n / muestreo.
    2. Ciclo de lectura = lo que tarda una vuelta completa: leer, empalmar y escribir todos los canales.
    3. Margen = duración de la ventana / ciclo.
- Ejemplo: ventana de 1 s y ciclo de 0,5 s dan un margen de 2. El programa exige al menos 1,5 al dimensionar y avisa durante el registro si baja de 1,2.
- Con más canales el ciclo crece, porque cada canal se lee uno detrás de otro. La ventana automática tiene en cuenta el número de canales.
- Importante: la ventana automática no usa el ciclo real. Usa un modelo del coste de lectura medido el 28-oct-2026 con el MXO34 (`t_lectura()` en `datalogger.py`). El ciclo real solo se vigila después, durante el registro, y se guarda como `ciclo_max_s`.
- Con ventanas muy cortas (del orden de 1 ms) el ciclo casi siempre supera la ventana, porque leer por la red y por el PC tarda decenas de milisegundos como mínimo. Por eso el programa parte del ciclo para fijar la ventana, no al revés.

---

## Parte B. Ideas de mejora

Estas ideas no vienen del código: las propone Claude a partir de cómo funciona el Roll y el panel. Ninguna está probada. Criterio fijado por Kevin el 13-dic-2026: la solución no debe exigir nada extra del montaje.

### Idea 1. Guardar la hora del PC de cada lectura

- Propone guardar una marca por foto (hoy solo la mediana) y comprobar después que el avance en muestras cuadra con el tiempo transcurrido por el muestreo.
- Detecta pérdidas grandes y deriva acumulada. Es una auditoría, no una garantía muestra a muestra, por el jitter del PC.
- Estado: comentada. Pendiente de decidir. D1 ya deja datos preliminares (residuo de avance).

### Idea 2. Ventana más grande

- Propone una ventana más ancha para que el solape contenga algún rasgo único (un pico de ruido, un pequeño escalón) y el empalme deje de ser ambiguo.
- Límite: con una señal realmente plana en toda la ventana, ninguna ventana ayuda.
- Coste: una ventana mayor tarda más en leerse. La ventana automática se limita a 60 s.
- Estado: en valoración.

### Idea 3. Referencia conocida en un canal libre (descartada)

- Propone inyectar una señal conocida y no periódica (una rampa lenta o una secuencia pseudoaleatoria) como ancla única para empalmar todos los canales.
- Estado: descartada por Kevin el 13-dic-2026. Motivo: hace depender el funcionamiento de tener un canal libre, que a veces se tiene y a veces no, y el objetivo es no depender de ello.

### Idea 4. Leer más rápido

- Propone reducir el ciclo de lectura respecto a la ventana para dar más holgura al reloj del PC al elegir candidato.
- Estado: aceptada por Kevin el 13-dic-2026 como línea de trabajo, ligada a la idea 6. No exige nada extra del montaje. Depende de cada ordenador y de los procesos que tenga en marcha, por eso empieza por medir. Plan en cuatro pasos:
    1. Caracterizar el ciclo real en el equipo: cuánto tarda la lectura, el empalme y la escritura, para cada combinación de canales y muestreo (idea 6).
    2. Con esos números, acelerar solo la parte que más pese. Si domina la escritura, escribir en bloques o en otro hilo. Si domina el empalme, optimizar la búsqueda.
    3. Dejar el equipo limpio durante los registros importantes: sin antivirus escaneando ni otros procesos pesados.
    4. Usar los números medidos para fijar la ventana, en lugar del modelo de octubre, que puede no reflejar ya el equipo.
- Límite conocido: el enlace con el osciloscopio tiene una velocidad máxima, que fija el tope de 12,5 MSa/s sumando canales. No se sabe qué parte del ciclo domina hoy: hay que medirlo.

### Idea 5. Aprovechar que la señal es periódica y conocida

- Propone exigir que el avance entre fotos sea un múltiplo coherente del periodo conocido.
- Estado: pendiente de comentar. Con el criterio de no exigir nada extra, tendría el mismo problema que la idea 3: solo sirve si se conoce el periodo.

### Idea 6. Medir por separado lectura, empalme y escritura

- Propone registrar cuánto tarda cada parte del ciclo, no solo el ciclo entero, y caracterizar su media y su jitter con registros reales.
- Surgió al preguntar si el tiempo de guardado se tiene en cuenta (A9).
- Estado: aceptada por Kevin el 13-dic-2026 como base de la idea 4. Es el primer paso. Preparada como D1.

### Idea 7. MXO AI Connect como herramienta previa para validar comandos SCPI

- Propone usar MXO AI Connect (servidor MCP gratuito de R&S, con la ayuda del MXO 3 dentro) como primera herramienta antes de probar a ciegas cualquier comando: consultar la ayuda, probar la orden suelta con aprobación una a una y mirar la pantalla. Ejemplo que Kevin recuerda sin resolver: apagar el osciloscopio por SCPI.
- Criterio de Kevin (13-dic-2026): en pruebas, mejoras o validación de comandos, el osciloscopio pasa siempre por él antes de hacer ensayo y error. Hay que contemplarlo en serio y dejarlo como regla.
- Origen: auditoría del 2-dic-2026 (Manu). Hoy solo se usa su búsqueda en la ayuda del MXO 3. Las otras funciones están sin usar por la norma de no conectarlo a la vez que el panel. Nada se ha probado: la auditoría fue solo de lectura.
- Pistas que enlazan con el datalogger: exportar varios canales de una vez, hoy canal a canal (idea 4), y `EXPort:WAVeform:DATA?` frente a `CHANnel:DATA:VALues?`, aún sin probar en Roll.
- Normas si se amplía su uso: panel en «Modo manual» y sin datalogger ni ensayo; `--scpi-idle-timeout` corto; aprobación en cada `scpi_write` y `scpi_query`; guardar `*SAV 99` y restaurar al terminar; usar señales sin datos de proyecto.
- Estado: aceptada como regla de trabajo para validar comandos, pendiente de definir cómo se aplica y de la primera sesión de prueba. No es una mejora del datalogger en sí, sino de método.

---

## Parte C. Pendientes

- Pruebas en continuo de Kevin: con qué señal se hicieron y cuánto valieron huecos y empalmes ambiguos.
- Caracterizar el jitter del ciclo con registros reales (D1).
- Caracterizar cuánto tarda de verdad un ciclo en el equipo de Kevin, para cada combinación de canales y muestreo que se use, y compararlo con el modelo de coste de lectura (A13) para saber el margen real (D1).
- Decidir qué ideas de la Parte B pasan a código y con qué prioridad. La implementación irá aparte, una vez comprendida cada idea.
- Confirmar la dirección del osciloscopio: `medir_lectura.py` y `validar.py` tienen fija la IP 10.127.105.105, mientras `datalogger.py` usa por defecto `mxo34-102098.local`.

---

## Parte D. Plan de pruebas

Cada prueba dice qué se hace, qué se mide y cómo se lee el resultado. Solo cubre las ideas aceptadas o en valoración: 1, 2, 4 y 6. La 3 está descartada y la 5 sigue sin valorar.

| Idea | Prueba | Qué se hace | Qué se mide | Cómo se lee | Estado |
| --- | --- | --- | --- | --- | --- |
| 6. Medir por separado | D1. Perfil del ciclo | Registro por configuración con el ciclo cronometrado por fases (lectura, empalme, escritura) y por canal. Configuraciones: 1, 2 y 4 canales con los muestreos habituales y ventana automática. Repetir con el PC cargado. | Media, p95, p99 y máximo de cada fase. Ciclo total. Margen = ventana / ciclo máximo. | La fase dominante dice qué acelerar. Un margen por debajo de 1,5 con el ciclo máximo marca una configuración insegura. | **Preparada** (`datalogger\pruebas_mejora.py`, id `datalogger_d1_perfil_ciclo`) |
| 4. Leer más rápido | D2. Antes y después, y prueba de ruptura | Misma configuración antes y después de cada optimización. Aparte, alargar el ciclo a propósito con una pausa hasta que aparezca el primer hueco. | p99 del ciclo y número de huecos. Relación ciclo / ventana a la que sale el primer hueco. | Una optimización vale si baja el p99 del ciclo con 0 huecos. La ruptura confirma que el hueco aparece cuando el ciclo supera la ventana y cuánto margen real hay. | Sin preparar. Depende de D1. |
| 2. Ventana más grande | D3. Ambigüedad frente a ventana | Sin osciloscopio: simular con señales sintéticas (casi plana con picos ocasionales, cuadrada limpia, con ruido) variando la ventana de 1 a 60 s. Con osciloscopio: registrar la señal real habitual con una ventana corta y otra larga. | Empalmes ambiguos, longitud correcta del registro, y tramo plano más largo frente al tamaño del solape. | La ventana mínima a la que desaparecen los ambiguos para cada tipo de señal. Si la señal real es plana de verdad, no desaparecen con ninguna ventana. | Sin preparar. |
| 1. Hora de cada lectura | D4. Hora del PC por lectura | Registro de 1 h con una señal periódica conocida (sirve la del compensador de sonda), guardando la hora del PC de cada lectura. Pasar después `verificar_periodica.py`. | Diferencia entre las muestras avanzadas y (tiempo transcurrido × muestreo) en cada lectura: su dispersión y su tendencia. Escalones del verificador. | La dispersión da el tamaño mínimo de pérdida que la auditoría puede detectar. La tendencia es la deriva del reloj del osciloscopio frente al del PC. | Sin preparar. D1 da datos preliminares. |

### D5. Continuidad con señal ambigua (transversal)

- Registrar la señal cuadrada limpia del compensador de sonda con ventana corta y con ventana larga, y forzar una perturbación del reloj del PC.
- Medir `empalmes_ambiguos` y pasar `verificar_periodica.py`, que detecta un escalón por una sola muestra perdida.
- Responde a la pregunta de fondo: cuando el empalme es ambiguo, ¿el registro sale bien o mal en la práctica?
- Estado: sin preparar.

### Orden propuesto

1. D1, porque D2 y D4 dependen de conocer el ciclo real.
2. La parte sin osciloscopio de D3, que se puede hacer ya con el código de empalme.
3. D2, con lo que diga D1.
4. D4.
5. D5 y la parte con osciloscopio de D3.

### D1: cómo se lanza

**Montaje.** Osciloscopio encendido y en la red, con una señal en cada canal que se vaya a probar (vale la del compensador de sonda). Sin señal, ese canal da empalme ambiguo y la medida no es representativa. No usar el osciloscopio desde el panel mientras dura.

**Con las demás pruebas pendientes** (versión corta: 120 s por configuración, unos 16 min):

```
python pruebas\lanzar_pendientes.py --solo datalogger_d1_perfil_ciclo
```

**A mano** (desde `datalogger\`):

```
python pruebas_mejora.py                         versión completa: 600 s por configuración, unos 70 min
python pruebas_mejora.py --rapida                60 s por configuración
python pruebas_mejora.py --con-carga             repite cada configuración con el PC cargado (CPU y disco)
python pruebas_mejora.py --host 10.127.105.105   osciloscopio por IP
python pruebas_mejora.py --canales "1;1,2" --sr 500e3,1e6 --duracion 300
```

Matriz por defecto: canales 1, 1+2 y 1+2+3+4, a 100 kSa/s y 1 MSa/s, con ventana automática.

**Qué hace.** Ejecuta `datalogger.py` sin modificarlo y cronometra por fuera cada lectura, cada empalme y cada escritura de cada canal. Mide el `datalogger.py` que lanza el panel (constante `DATALOGGER` de `osciloscopio.py`) si existe en el PC; si no, la copia de `datalogger\`. El informe dice cuál y su huella, para saber si la copia del repositorio y la del panel coinciden.

**Marca y parada.** Deja la marca `mxo_datalogger_activo.marca`, como cualquier datalogger lanzado fuera del panel, y el panel no toca el osciloscopio. Parar: Ctrl+C o crear `datalogger\pruebas_mejora.parar`. El osciloscopio recupera su configuración previa por el mismo mecanismo que `datalogger.py`, y el informe se escribe con lo medido hasta entonces. Los `.h5` de prueba son temporales y se borran (`--conservar` los guarda). Comprueba el disco libre y omite la configuración que no quepa.

**Resultado.** `pruebas\informes\datalogger_D1_<fecha>\` (no se sube al repositorio) con `INFORME_D1.md`, `resumen.json` y un CSV por configuración. Veredicto por configuración: margen = ventana / ciclo máximo; seguro desde 1,5, justo entre 1,2 y 1,5, inseguro por debajo de 1,2 o con cualquier hueco. En `lanzar_pendientes.py` lo seguro sale como OK, lo justo o inseguro como AVISO y lo que no se pudo medir como FALLO u OMITIDA: D1 mide, no valida.

**Estado.** Probado solo con un osciloscopio simulado en un ensayo de desarrollo. Pendiente de la primera ejecución real con el MXO. Tras esa primera ejecución, comprobar la pantalla y el horizontal del osciloscopio.

**Aún por construir** (para el resto de pruebas):

- Guardar las horas de cada lectura dentro de `datalogger.py` (D4).
- Un script sin osciloscopio que barra ventanas y tipos de señal y cuente ambiguos (D3).
- Una pausa configurable para la prueba de ruptura (D2).
