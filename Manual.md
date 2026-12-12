# Manual de Heightmap Studio

## Primera reconstrucción

1. Abre el ejecutable portable. En **Mapa → Cambiar cuadrícula** indica las filas y columnas.
2. En **Inicio**, elige una carpeta, varios sectores o un mapamundi. El informe de importación identifica archivos ilegibles, coordenadas inválidas y duplicados. Si dos archivos ocupan una celda, se conserva el primero aceptado.
3. En **Mapa**, revisa las miniaturas. Las rayas diagonales señalan huecos y transparencia. Pulsa una celda para seleccionarla. Puedes girarla, reflejarla o intercambiarla con otra.
4. Pulsa **Generar heightmaps automáticamente**. Revisa **Exterior**, **Océanos**, **Lagos**, **Ríos** y **Confianza**. El inspector inferior muestra el color y la altura de la muestra de previsualización bajo el cursor.
5. Define en **Exportación** los metros que abarcará cada sector de Unity. El estudio deja estas dos dimensiones pendientes de tu decisión. Para una primera inspección puedes elegir 257 o 513 muestras.
6. Selecciona los archivos que necesitas y pulsa **Exportar y validar**. En la carpeta elegida se creará `Heightmap_Export`. Guarda el proyecto con **Ctrl+S**.

## Coordenadas, círculo y referencia

Una unidad horizontal del editor equivale a un sector. Los centros de los sectores están a media unidad de sus bordes. La primera fila geográfica está al norte y la primera columna, al oeste. La rueda acerca el mapa, arrastrar lo desplaza y **Encuadrar** recupera la extensión completa.

En modo **Circular**, el análisis combina el color crema, componentes conectados y la periferia de un círculo global. Para un inventario incompleto, el círculo inicial queda centrado en la cuadrícula. Si ves nieve clasificada como exterior, desactiva la estimación automática y ajusta centro y radio observando la máscara. El radio es una fracción del lado menor del mapa completo.

**Excluir** guarda la máscara de validez y sitúa los píxeles exteriores en la cota mínima. **Océano profundo** los hace válidos a esa profundidad. **Identificar** conserva además la máscara específica del exterior incluso con las máscaras temáticas desactivadas. El modo **Plano** utiliza el alfa de la imagen para la validez y prescinde del recorte circular.

Puedes cargar una referencia completa en **Mapa**. La capa **Referencia** permite comprobar las costas y el ajuste del círculo. **Comparar y alinear sector** estima la traslación mediante correlación de fase y pide confirmación antes de aplicarla. Una respuesta débil, una deformación local o una costa muy modificada requieren inspección visual.

## Alturas y color

Los metros representan una reconstrucción aproximada de una ilustración. La clasificación pondera el color, la diferencia perceptual en CIELAB, el tono y la iluminación local. La confianza cae cuando varias categorías explican igualmente bien una muestra o cuando el color queda lejos de toda la paleta.

En **Alturas → Editar paleta** puedes cambiar el color RGB, la altura representativa, la tolerancia, el tipo de superficie y la intensidad regional del detalle. Una tolerancia mayor amplía la influencia de la categoría. Usa **Muestrear color en el mapa** para añadir una categoría a partir de una fuente y **Guardar paleta** para reutilizarla en otros proyectos. La capa **Categorías** muestra la categoría dominante. Los archivos `Masks/Category-XX` siguen el orden de la paleta del JSON.

El rango inicial va de −8000 a +8000 m. El nivel del mar comienza en 0 m. La escala es lineal en todos los sectores. En esta configuración, el mar se codifica como 32768 y una unidad digital representa aproximadamente 0,244 m. El exponente de la curva y la intensidad del relieve modifican las tierras emergidas.

## Líneas, costas y cauces

En **Análisis → Líneas detectadas** se ven los segmentos estrechos horizontales y verticales. La corrección interpola el color circundante antes del cálculo de alturas. Aumenta la protección para intervenir en menos trazos. Los pinceles **Corregir línea** y **Proteger línea** permiten incluir o excluir zonas de la máscara.

Las plataformas combinan los tonos azules con la distancia al litoral. Los lagos toman su cota de las orillas y los cauces se excavan en la elevación local. Para corregir una interpretación, selecciona **Edición → Tierra, Océano, Río o Lago** y pulsa sobre el mapa. El diagnóstico de hidrología cuenta tramos cortos y posibles contrapendientes tomando como referencia el océano. En cuencas endorreicas o junto a lagos, la dirección inferida puede ser ambigua.

## Detalle, erosión y pinceles

Las amplitudes terrestre y submarina se expresan en metros. Su valor inicial es cero. Las octavas añaden escalas más finas y la persistencia regula cuánto pesa cada una. La lacunaridad controla la relación entre sus frecuencias. El ruido continuo utiliza la semilla y las coordenadas del mundo. En el océano se combinan variaciones de fondo, crestas y depresiones. Estos detalles son sintéticos.

La erosión térmica redistribuye los saltos de altura entre vecinos. La hidráulica aproxima la escorrentía y el transporte local de sedimentos. Aumentar las iteraciones aumenta el coste. Usa **Antes del detalle** para comparar con la reconstrucción geográfica inicial. Los pinceles trabajan en unidades de sector y aplican un efecto gradual desde el centro. **Restaurar** recupera las alturas anteriores a la edición manual en la zona del pincel. **Ctrl+Z** y **Ctrl+Y** recorren el historial de la sesión.

## Vistas 3D y proyección experimental

En **Malla 3D**, arrastra con el botón izquierdo para girar, con el derecho para desplazar y usa la rueda para acercar. Pulsa sobre la malla para seleccionar el sector. **Configuración** permite mostrar el nivel del océano, cambiar la exageración vertical y comparar el relieve antes del detalle. La malla reducida se dibuja por CPU.

Activa **Mapa → Planetario** y define **Configuración → Ortográfica** solo si esa hipótesis cartográfica sirve para tu fuente. Ajusta la latitud y longitud del centro. **Globo experimental** muestra la cobertura y **Equirectangular** exporta una imagen de 2048 × 1024 con su máscara desde el nivel de previsualización. El hemisferio desconocido permanece sin datos.

## Exportación y validación

- **Unity** usa RAW UInt16 sin cabecera. La configuración inicial es 4097 muestras y Little Endian. Puedes invertir las filas y la numeración por separado. El origen X/Z desplaza el conjunto en metros. La fila norte ocupa el mayor valor Z.
- **TerreSculptor 2.0** admite la importación de terrenos desde **File → Import Terrain**. Para R16, introduce las dimensiones del sector, la profundidad de 16 bits sin signo y la convención de bytes registrada en los metadatos. PNG y TIFF incluyen dimensiones y profundidad. La documentación especifica un límite de 32767 por lado para imágenes grises de 16 bits. Para el atlas de 40961 muestras, utiliza los sectores independientes. [Manual oficial de TerreSculptor 2.0](https://www.demenzunmedia.com/support/terresculptor/TerreSculptor-2.0-Reference-Manual.pdf)
- **Texturas** guarda RGB a 4096 × 4096 por sector. **Heightmaps** guarda 129, 257, 513, 1025, 2049 o 4097 vértices por lado. Dos sectores vecinos comparten una fila o columna de vértices.
- **Global** ensambla un RAW UInt16 y una máscara UInt8 en disco. Las dimensiones son columnas × (resolución − 1) + 1 y filas × (resolución − 1) + 1. Los huecos quedan señalados en la máscara.
- El importador opcional se entrega en `Unity/ImportHeightmapTerrain.cs`. Copia el archivo en `Assets/Editor` del proyecto de destino. Elige **Tools → Heightmap Studio → Importar terrenos** y selecciona `Metadata/world_metadata.json`. Se crea un grupo nuevo, un TerrainData por sector y los huecos de terreno correspondientes a la máscara. Guarda la escena cuando hayas revisado la colocación.
- El patrón de nombres acepta `{row}`, `{col}` y formatos como `{row:02}`. La numeración sur cambia los nombres, mientras que **Invertir filas** cambia el orden de las muestras dentro de cada archivo.

La validación relee los archivos escritos y compara los cuatro lados compartidos cuando hay vecinos. El informe da el número de uniones, su salto máximo y medio en unidades digitales y el cambio de pendiente entre las muestras inmediatas. Un cambio de pendiente puede ser natural incluso con alturas idénticas. Consulta `Reports/seams.json` para localizar una unión por fila, columna, lado e índice. **Verificar una exportación** repite la medición sobre los archivos elegidos. La vista **Diagnóstico de uniones** muestra contrastes entre muestras adyacentes de la previsualización. La medición exacta se realiza sobre los archivos definitivos.

## Memoria, guardado y reanudación

El mosaico de contexto se procesa a resolución reducida. La exportación recupera las fuentes bajo demanda y usa bloques con solapamiento, una caché acotada y matrices de sector mapeadas en disco. La RAM y los hilos se ajustan en **Configuración**. El presupuesto orienta el tamaño de las estructuras de trabajo. Qt, los decodificadores y la caché del sistema operativo también consumen memoria. OpenCL acelera la transformación de color en imágenes suficientemente grandes cuando OpenCV dispone de un controlador compatible.

Un lote de 100 sectores RAW de 4097 necesita 3,36 GB decimales solo para las alturas. Las máscaras de validez, los formatos adicionales y las texturas ocupan espacio aparte. El programa comprueba el espacio de salida y el temporal. Un mapamundi PNG grande puede requerir una caché RGBA de cuatro bytes por píxel. Los PNG sin entrelazar se decodifican por filas.

**Cancelar** detiene la tarea en un punto seguro. Para reanudar, abre el mismo proyecto y selecciona el mismo destino. El manifiesto de trabajo conserva los sectores completos y sus hashes. Los sectores incompletos o alterados se vuelven a generar. Para cambiar parámetros, utiliza otra carpeta de exportación.

El archivo `.ehmap` guarda fuentes, posiciones, paleta, ediciones, semilla, configuración y destino de la última tarea. Las rutas de sectores en la misma unidad se guardan relativas al proyecto. Guarda las imágenes junto con él si vas a moverlo. La recuperación de sesión y las previsualizaciones se guardan en la carpeta local del usuario. Al abrir la aplicación se ofrece recuperar una sesión pendiente.

