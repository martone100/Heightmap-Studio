# Heightmap Studio · Windows Alpha 1.0

![Logo de Heightmap Studio: dos cumbres dibujadas con curvas de nivel](logo.png)

**Heightmap Studio** convierte mapas topográficos ilustrados en mapas de altura de 16 bits para crear terrenos en **Unity** y **TerreSculptor**. Es una aplicación de escritorio en español para Windows 11 que procesa las imágenes en el equipo, sin conexión a Internet.

Importa un mapa completo en PNG o WEBP, o reúne los fragmentos de un atlas en una cuadrícula. La aplicación estima el relieve a partir de los colores y del contexto geográfico. Distingue el terreno, el océano, los lagos y los ríos, e identifica el fondo exterior de los mapas circulares. Las altitudes son estimaciones derivadas de la ilustración.

- **Inspecciona el resultado.** Alterna entre el mapa original, el relieve sombreado, las curvas de nivel, la batimetría y las máscaras. Acércate para revisar el detalle de la zona visible o explora el terreno en 3D.
- **Ajusta el relieve.** Edita la paleta de elevaciones, corrige artefactos, retoca las alturas con pinceles y añade ruido procedural o erosión. Guarda las fuentes, los parámetros y las ediciones en un proyecto.
- **Exporta terrenos por sectores.** Genera PNG, TIFF o RAW de 16 bits con hasta **4097 × 4097 muestras por sector**. Todos los sectores usan la misma escala vertical. La aplicación compara los bordes y vértices compartidos y genera un informe de validación.
- **Prepara la importación.** Exporta máscaras y metadatos de escala y orientación. El importador opcional para Unity coloca los terrenos, conecta los vecinos y aplica la máscara de validez. En TerreSculptor puedes importar el PNG de 16 bits desde el menú de terrenos.

## Abrir la aplicación

En `Windows_Builds`, abre **Heightmap Studio_Windows_ALPHA_1.0_Portable.exe**. El **Installer.exe** copia esa misma aplicación en la carpeta de programas de tu usuario y crea un acceso en Inicio. Para retirar la instalación, elimina el acceso y la carpeta `%LOCALAPPDATA%\Programs\Heightmap Studio`. Los proyectos se guardan en la ubicación que elijas.

En **Inicio → Importar carpeta** selecciona los sectores. Revisa las máscaras y las alturas con **Generar heightmaps automáticamente**. Selecciona la escala física y los archivos en **Exportación**. Consulta el [manual en español](Manual.md) y el [registro de limitaciones](Limitaciones.md).

## Ejecutar y compilar desde el código

El entorno fijado utiliza CPython 3.12 x64 en Windows 11. Para ejecutar la aplicación distribuida basta con el portable. Para desarrollar o recompilar:

1. Instala CPython 3.12 x64 con el lanzador `py`.
2. Ejecuta `Instalar.cmd` para crear `.venv` e instalar las versiones fijadas. Si está disponible la carpeta local `.wheels`, usa esos paquetes sin conexión. Puedes prepararla en otro equipo Windows x64 con `py -3.12 -m pip download --only-binary=:all: -r requirements-build.txt -d .wheels`.
3. Ejecuta `Ejecutar.cmd` para abrir Studio desde las fuentes.
4. Ejecuta `Compilar.cmd`. Este comando ejecuta las pruebas, construye el portable con PyInstaller, compila el instalador con el compilador C# de .NET Framework y comprueba ambos binarios. La comprobación del instalador extrae y verifica la carga útil en una carpeta temporal.

Para repetir solo las pruebas:

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\python.exe tests\check_builds.py
.venv\Scripts\python.exe tests\check_unity.py 'C:\Program Files\Unity\Hub\Editor\6000.4.3f1\Editor\Unity.exe'
```

La última prueba usa un proyecto temporal independiente y necesita una licencia de editor activa. Verifica los datos importados mediante las API de Unity Terrain.

Para comprobar también un atlas real ubicado fuera del proyecto, define la variable de entorno `HEIGHTMAP_STUDIO_MAP_DIR` con su carpeta antes de ejecutar las pruebas. La suite identifica las imágenes por coordenadas, exporta a una carpeta temporal y mide las uniones.

Para procesar un proyecto ya configurado por lotes:

```powershell
& '.\Windows_Builds\Heightmap Studio_Windows_ALPHA_1.0_Portable.exe' --export-project 'D:\Atlas\mundo.ehmap' 'D:\Exportaciones\mundo'
```

## Organización

| Archivo | Responsabilidad |
|---|---|
| `project.py`, `sources.py` | Inventario, coordenadas, orientación, persistencia, lectura y caché de originales |
| `terrain.py` | Máscaras, hidrología, clasificación, detalle sintético, edición y erosión |
| `studio.py`, `views.py` | Flujo de escritorio, trabajadores, inspección, vistas 2D y malla 3D |
| `projection.py` | Transformación ortográfica de la cobertura conocida |
| `exporter.py` | Bloques globales, escala UInt16, escritura, reanudación, metadatos y validación |
| `ImportHeightmapTerrain.cs.txt` | Plantilla independiente del importador para Unity Editor |
| `tests`, `packaging` | Pruebas automáticas, verificación de entregables y construcción |

El contexto global reducido permite distinguir masas de agua que atraviesan sectores. En la exportación, cada muestra de altura pertenece a un bloque de coordenadas globales con un margen de vecinos. Dos sectores que solicitan su vértice común usan la misma ventana de cálculo. La validación posterior compara los datos decodificados de cada formato.

## Publicar el código en GitHub

Crea en GitHub un repositorio público llamado `heightmap-studio` y déjalo vacío. Abre PowerShell en la carpeta de la aplicación y sustituye `TU-USUARIO` por tu nombre de usuario.

```powershell
git init -b main
git add .
git status --short
git commit -m "Publicar Heightmap Studio Alpha 1.0"
git remote add origin https://github.com/TU-USUARIO/heightmap-studio.git
git push -u origin main
```

La carpeta de publicación contiene código, pruebas y documentación. Revisa la lista de archivos antes del primer commit. Las dependencias instaladas, las compilaciones de Windows y las exportaciones se generan localmente. Elige una licencia si quieres conceder permisos de reutilización del código. Si distribuyes los ejecutables, revisa las condiciones de las dependencias incluidas y adjúntalos a una Release de GitHub.

- [Publicar código local en GitHub](https://docs.github.com/en/migrations/importing-source-code/using-the-command-line-to-import-source-code/adding-locally-hosted-code-to-github)
- [Gestionar Releases](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository)
