# PRD de Zorro: port y launcher

17 dic 2026 · @maxi

## Resumen

Zorro es un fork de VODKA v0.7.7 (GPL-3.0) que busca rendir mejor que VODKA en el mismo PC y en las mismas escenas, partiendo de su código y no de cero. La primera meta es la primera release de Zorro: al menos una mejora medida contra VODKA, sin ninguna regresión visual.

Lo que diferencia a Zorro es el método. Todos los ports del ecosistema cometen los mismos errores: miden con corridas contaminadas, rompen el caché de shaders y prueban poco en hardware distinto al del autor. Zorro pone la medición reproducible y los tests de shaders antes que las funciones nuevas.

El producto tiene dos partes, con estrategias distintas (decisión del 17 dic 2026, opción B):

- **Runtime** (`zorro.exe`, la capa de compatibilidad): parte del código de VODKA y se mejora por áreas, midiendo cada cambio.
- **Launcher** (`zorro-launcher.exe`): propio, escrito desde cero en Tauri, sin código del launcher de VODKA. Vive en `zorro-launcher/`. El launcher heredado de VODKA (`launcher/`) queda solo como respaldo hasta que el propio lo reemplace.

## Contexto

Zorro parte de VODKA v0.7.7 (commit `6a4f304`, 17 de diciembre de 2026): unas 456 mil líneas de Rust y 115 shaders HLSL de reemplazo. La Xbox Series usa CPU x86-64 y GPU RDNA 2, así que el código del juego corre directo en el procesador. El trabajo está en reemplazar las APIs de Xbox, traducir los shaders y adaptar D3D12 y la memoria.

| Proyecto | Relación con Zorro | Qué tomar de él |
|---|---|---|
| VIctory | Origen de toda la familia | Contexto histórico |
| larp / LarpCity | Base de VODKA | Arreglos que VODKA no haya traído |
| VODKA | Base directa de Zorro | Todo; se sincroniza periódicamente |
| vodka-rdna | Fork de VODKA para AMD | Arreglos para Radeon |
| sixmoon | Rama paralela con la misma estructura | Limpieza de caché viejo, logs de la preparación de shaders, resumen en los logs |

Errores que se repiten en estos proyectos y que Zorro debe evitar:

- **Traducción de shaders:** humo rojo por un optimizador que borraba un valor en uso, humo parpadeando, tiles de ray tracing faltantes en una RTX 5090.
- **Caché de shaders:** sixmoon 1.3.8 cambió por error la huella del traductor, obligó a todos a recompilar y juntó 17.9 GB de shaders viejos.
- **VRAM:** es el tema más repetido del changelog de VODKA (44 menciones); en tarjetas de 8 GB no alcanza.
- **Medición:** el registro de lecciones de VODKA marca comparaciones inválidas por caídas de GPU o datos contaminados. Opciones que ahorraban 428 MB de VRAM empeoraron el p99 hasta un 28%.
- **AMD:** VODKA se caía en Radeon al compilar shaders; por eso existe vodka-rdna.
- **Logs vacíos:** a sixmoon le llegaban reportes sin datos porque la preparación de shaders no escribía nada.

## Usuarios y hardware objetivo

Zorro apunta a jugadores de PC con su propia copia del juego y una NVIDIA RTX de 8 GB o más; AMD RX 6000+ queda como segundo objetivo.

| Segmento | Hardware | Prioridad | Por qué |
|---|---|---|---|
| NVIDIA de 8 GB | RTX 3060 Ti/3070/4060 y similares | Principal | Es donde VODKA sufre más: VRAM justa y tirones |
| NVIDIA de 12 GB o más | RTX 4070 en adelante, RTX 50 | Principal | Base de jugadores grande y estable |
| AMD Radeon | RX 6000, 7000, 9000 | Secundaria | En VODKA es experimental y con caídas de driver |
| Linux | Proton o Wine | Fuera de foco al inicio | Se hereda de VODKA sin trabajo propio |

Equipo de desarrollo: torre con RTX 5060 Ti de 16 GB, Ryzen 7 5700X (AVX2), 32 GB de RAM, Windows 11 y CachyOS en dual boot. Cumple los requisitos de VODKA. Le falta una tarjeta de 8 GB y una Radeon para probar los dos segmentos donde hay más por ganar.

## Metas y métricas

La primera release de Zorro se publica solo si mejora al menos una métrica principal contra VODKA 0.7.7 en el mismo PC, sin empeorar las demás ni el aspecto visual. **"No empeorar" significa quedar dentro de la tolerancia indicada o dentro del ruido medido con corridas A/A, lo que sea mayor.** Las metas de abajo son una propuesta; se ajustan después de medir la línea base propia.

VODKA publicó estas cifras en una RTX 3070 de 8 GB (1080p, DLSS Calidad, perfil Series S). Sirven de referencia, pero la comparación válida es VODKA contra Zorro en la torre, con la misma configuración.

| Métrica | VODKA 0.7.7 (su medición) | Meta de Zorro |
|---|---|---|
| Tirones de 50 ms o más por minuto, manejando a 180 km/h | 10 en total (ruta sin duración publicada) | La mitad que VODKA, por minuto, en la ruta fija de Zorro |
| p99 de frame time, manejando a 180 km/h | 42.88 ms | 10% menos que VODKA |
| FPS promedio, centro de la ciudad | 40.34 | Igual o mejor (tolerancia 2%) |
| p99 de frame time, centro de la ciudad | 35.74 ms | Igual o mejor (tolerancia 2%) |
| VRAM, mediana | 5,655 MB | No empeora (ver nota) |
| Regresiones visuales | 0 | 0 |

**Nota sobre VRAM:** el uso de VRAM se adapta a la memoria disponible, así que una mediana medida en 16 GB no se compara con la de VODKA en 8 GB ni representa ese caso. Mientras no exista una forma de limitar el presupuesto de VRAM en la torre, la VRAM es una métrica de "no empeora" y no una meta de mejora.

Reglas de la métrica:

- El FPS promedio nunca basta solo; cada resultado incluye p50, p95, p99 y tirones por minuto de 50 y 100 ms.
- Las rutas tienen duración fija.
- Antes de comparar builds, se hacen corridas A/A para medir el ruido.
- Mínimo 3 corridas válidas por build, en orden alternado, con caché caliente igual para ambos.
- Se comparan medianas; una mejora cuenta solo si la diferencia supera el ruido A/A.
- Una corrida con caída de GPU se descarta junto con su par y se repite; queda anotada en el registro.
- Una configuración distinta entre builds invalida la comparación completa.

## Requisitos del port

El runtime primero tiene que comportarse exactamente como VODKA; recién ahí se optimiza, y una sola área a la vez.

| ID | Requisito | Prioridad | Criterio de aceptación |
|---|---|---|---|
| R1 | Compilar `zorro.exe` en la torre con la toolchain fijada (Rust 1.98.1, MSVC) | P0 | Build de release sin errores y tests de Rust en verde |
| R2 | Paridad con VODKA 0.7.7 | P0 | Mismas escenas, mismos FPS dentro del ruido (corridas A/A) y sin diferencias visuales: capturas en fotogramas fijos comparadas con diff perceptual bajo un umbral fijado, más clips en movimiento revisados a mano |
| R3 | Arnés de medición reproducible en `bench/` (PresentMon, nvidia-smi y scripts de control; `scripts/virage` necesita una DLL privada) | P0 | Rutas fijas, 3 o más corridas por build, exporta CSV con p50/p95/p99, tirones por minuto y VRAM. *Listo para la primera sesión; falta probarlo en Windows con el juego.* |
| R4 | Una mejora focalizada en un área elegida (tirones al manejar, VRAM o preparación de shaders) | P0 | Cumple su meta en la tabla de métricas, sin regresiones |
| R5 | Tests de regresión para cada cambio en el traductor de shaders | P0 | Cada arreglo trae su test; el índice de `scripts/regressions.mjs` lo encuentra |
| R6 | Caché de shaders estable entre versiones | P1 | La llave del caché es un hash del traductor, no la versión de la app. Cada release declara si invalida el caché; una actualización sin cambios en el traductor no recompila |
| R7 | Limpieza automática de caché viejo, como sixmoon | P1 | Borra de a poco las versiones viejas, sin bajar FPS (medido con el arnés de R3) |
| R8 | Logs desde el inicio de la preparación de shaders, con resumen (GPU, modo, FPS, VRAM, último error) | P1 | Un log de una sesión fallida trae la causa |
| R9 | Traer arreglos de vodka-rdna y sixmoon que VODKA no tenga | P1 | Cada uno con crédito y medido igual que R4 |
| R10 | Mejoras para AMD Radeon | P2 | Requiere una Radeon para probar |

## Requisitos del launcher

El launcher es propio y se escribe desde cero en `zorro-launcher/`. Se comunica con el núcleo solo por su línea de comandos y sus variables de entorno, que son un contrato estable:

- `<núcleo> run <exe del juego> --execute --console <series-s|series-x> [--card-budget <MB>]`
- `LARP_GAME_DIR`, `LARP_DATA_DIR`, `LARP_CACHE_DIR` y, si existe, `LARP_SHADER_REPLACE`.

Lo que diferencia al launcher de Zorro es la medición (Benchmark) y el diagnóstico (logs con resumen), no la cantidad de opciones.

| ID | Requisito | Prioridad | Estado | Criterio de aceptación |
|---|---|---|---|---|
| L0 | Configurar núcleo, juego, consola y límite de VRAM; jugar y ver el log en vivo | P0 | Hecho (v0.1.0) | Rutas validadas antes de jugar; un log por sesión con la línea de comandos usada; se puede detener el juego |
| L1 | Nombre, ventana y marca de Zorro | P0 | Hecho | Ningún texto ni ícono de VODKA como marca propia |
| L2 | Actualizaciones desde el repo de Zorro en GitHub y el mirror en Codeberg | P0 | Pendiente | Una release publicada en el repo de Zorro aparece como actualización, verificada con SHA-256 |
| L3 | Configuración separada de VODKA (`app.zorro.launcher`) | P0 | Hecho | Instalar Zorro no cambia la configuración, los datos ni el caché de VODKA |
| L4 | Ícono propio | P0 | Provisorio | Ícono definitivo; hoy hay uno provisorio (Z blanca sobre naranjo) |
| L5 | Página Benchmark: corre una ruta fija y muestra FPS, p99, tirones y VRAM | P1 | Pendiente | Exporta un CSV con el mismo formato del arnés R3 |
| L6 | Botón "Enviar log" con el resumen de R8 | P1 | Pendiente | El usuario adjunta un solo archivo al reportar un bug |
| L7 | Indicador del espacio que usa el caché de shaders, con botón para limpiarlo | P2 | Pendiente | Muestra GB usados y libera el caché viejo |
| L8 | Textos en español de Chile | P2 | Hecho en v0.1.0 | Sin voseo ni términos argentinos; otros idiomas después |
| L9 | Preparar shaders antes de jugar (`prepare-shaders`) con progreso | P1 | Pendiente | El primer arranque no se queda pegado sin explicar qué hace |
| L10 | Importar partidas de VODKA sin modificarlas | P1 | Pendiente | Copia, nunca mueve ni borra |
| L11 | Reemplazar al launcher heredado en las releases | P1 | Pendiente | El paquete de release trae solo `zorro-launcher.exe` |

## Fuera de alcance

- Reescribir el runtime desde cero. Se reemplaza por áreas, siempre midiendo. (El launcher sí es propio.)
- Distribuir archivos del juego, o extraerlos de la consola o ayudar a hacerlo.
- Funciones nuevas que no sean de rendimiento o estabilidad (nuevos escaladores, tienda de mods, partidas en la nube, ranking) mientras Zorro no le gane a VODKA en las métricas.
- macOS, y GPUs sin mesh shaders ni Shader Model 6.6.
- Trabajo propio en Linux más allá de lo que trae VODKA.

## Requisitos no funcionales

- **Licencia:** GPL-3.0-or-later. Cada release binaria se publica junto con el código exacto con que se compiló.
- **Créditos:** VODKA, larp, VIctory y cada contribuidor quedan nombrados en el README y en los comentarios; todo arreglo traído de otro fork enlaza su PR original.
- **Sin contenido del juego:** el repo y las releases no llevan archivos, assets, partidas ni cachés del juego. El marcador `.larp-root` impide escribir datos del juego dentro del código.
- **Nombre del juego:** en textos públicos se dice "el juego", sin nombrarlo ni usar su marca.
- **Cambios por defecto:** una opción solo se activa por defecto con evidencia de velocidad y una revisión visual (fotogramas A/A/B y clips en movimiento).
- **Caché:** cada release dice si obliga a recompilar shaders.
- **Contribuciones a VODKA:** cada PR sigue su plantilla, incluida la sección AI Disclosure con los modelos usados.

## Riesgos y supuestos

El riesgo bloqueante es no tener una copia legal del juego para medir: sin ella no se puede comprobar ninguna mejora.

| Riesgo | Impacto | Mitigación |
|---|---|---|
| No hay copia legal del juego para correr y medir | Bloquea R2 a R5 | Conseguir una copia propia antes de F2; mientras tanto avanzar F0 y la parte de F1 que no necesita el juego |
| La torre tiene 16 GB de VRAM y no reproduce los problemas de 8 GB | Las mejoras de VRAM no se pueden probar bien | Medir con `--card-budget 8192` (`limite_vram_mb` en el arnés), que limita el presupuesto pero no el ancho de banda; confirmar con usuarios de 8 GB. La primera mejora no ataca VRAM |
| VODKA saca versiones muy seguido y el fork queda atrás | Conflictos al sincronizar | Cambios chicos y aislados; sincronizar con VODKA en cada release suya |
| Curva de aprendizaje de Rust y D3D12 | Avance lento | Partir por el arnés de medición (Python y datos), que no toca el runtime |
| Mediciones contaminadas, como las que VODKA registró | Conclusiones falsas | Reglas de la sección de métricas; repetir corridas A/A para conocer el ruido |
| El editor del juego actúa contra los ports | El repo podría ser retirado | No nombrar el juego ni incluir nada suyo; mirror en Codeberg |

## Hitos

Cada fase termina en una puerta medible; ninguna fecha está fijada todavía. F1 es la que más pesa: sin una medición confiable, F3 no puede demostrar nada.

| Fase | Qué incluye | Puerta para pasar a la siguiente | Necesita el juego |
|---|---|---|---|
| F0: Build | Importar VODKA 0.7.7, toolchain fijada, CI | R1 cumplido: release compila y tests de Rust en verde | No |
| F1: Medición | Arnés de R3, rutas fijas, corridas A/A | Ruido A/A conocido y CSV reproducible en dos días distintos | Parcial (parseo y CSV no; corridas sí) |
| F2: Paridad | Comparar Zorro sin cambios contra VODKA | R2 cumplido: sin diferencias fuera del ruido ni visuales | Sí |
| F3: Mejora | Un área (R4) con sus tests (R5) | La métrica elegida cumple su meta sin regresiones | Sí |
| F4: Release | Launcher P0 (L1 a L4), notas de caché (R6), código publicado | Release en GitHub y Codeberg, con código exacto y créditos | No |

## Preguntas abiertas

- [ ] ¿Hay una copia legal del juego disponible para medir?
- [x] ¿Cuál es el usuario de GitHub para el repo y el updater? *`delgadoreyesmaximiliano-maker/zorrro`.*
- [ ] ¿Qué área ataca la primera mejora? *Propuesta: tirones al manejar o preparación de shaders, que se pueden medir en la torre de 16 GB.*
- [x] ¿Cómo probar el caso de 8 GB con una tarjeta de 16 GB? *Con `--card-budget 8192` del núcleo (`limite_vram_mb` en el arnés). Es una aproximación: hay que confirmarla con alguien que tenga 8 GB.*
- [ ] ¿Qué numeración usa Zorro? *Propuesta: no usar 0.8.0, que chocaría con una futura VODKA 0.8.0. Opciones: `0.7.7-zorro.1` o `Zorro 0.1.0 (basado en VODKA 0.7.7)`.*
- [ ] ¿Se mantiene el mirror en Codeberg?
- [ ] ¿Quién hace el ícono y la identidad visual?
