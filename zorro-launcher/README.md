# Launcher de Zorro

Launcher propio de Zorro, escrito desde cero en Tauri 2 (Rust + TypeScript). No usa código del launcher de VODKA (`../launcher/`), que queda solo como respaldo hasta que este lo reemplace.

## Qué hace (v0.1.0)

- Configura el núcleo, el ejecutable del juego, la consola (Series S o X) y un límite de VRAM opcional, útil para simular una tarjeta de 8 GB.
- Valida las rutas antes de dejar jugar.
- Arranca el núcleo, muestra su salida en vivo y permite detenerlo.
- Guarda un log por sesión, con la línea de comandos usada, y conserva los últimos 10.
- Usa carpetas propias (`app.zorro.launcher`) para la configuración, los datos, el caché y los logs. No toca nada de VODKA.

## Contrato con el núcleo

```
<núcleo> run <exe del juego> --execute --console <series-s|series-x> [--card-budget <MB>]
```

Variables de entorno: `LARP_GAME_DIR`, `LARP_DATA_DIR`, `LARP_CACHE_DIR` y, si existe la carpeta `shader-replace` junto al núcleo, `LARP_SHADER_REPLACE`.

## Desarrollo

```bash
pnpm install
pnpm tauri dev        # abre el launcher con recarga en vivo
pnpm build            # typecheck + build del frontend
pnpm test             # tests del frontend
cd src-tauri && cargo test && cargo clippy --all-targets
```

En Linux, Tauri necesita `libwebkit2gtk-4.1-dev` y `libgtk-3-dev`.

## Código

- `src-tauri/src/settings.rs`: configuración, validación y guardado atómico.
- `src-tauri/src/launch.rs`: línea de comandos del núcleo, arranque, log por sesión.
- `src-tauri/src/main.rs`: comandos para la interfaz.
- `src/main.ts`, `src/logic.ts`, `src/style.css`: la interfaz.
