# Componentes de terceros de Heightmap Studio Alpha 1.0

Los ejecutables de Windows incluyen Qt 6.8.3, PySide6 Essentials 6.8.3 y Shiboken6 6.8.3. Qt para Python está disponible bajo LGPLv3/GPLv3 o licencia comercial. Para los componentes distribuidos bajo LGPL, se aplican los derechos de modificación, sustitución y depuración previstos en esa licencia.

- [Qt 6.8.3 y licencias de sus módulos](https://doc.qt.io/qt-6.8/licensing.html)
- [Código fuente de Qt 6.8.3](https://download.qt.io/archive/qt/6.8/6.8.3/single/)
- [Código fuente de PySide6 y Shiboken6 6.8.3](https://code.qt.io/cgit/pyside/pyside-setup.git/tag/?h=v6.8.3)
- [Texto de la LGPLv3](https://www.gnu.org/licenses/lgpl-3.0.html) y [texto de la GPLv3](https://www.gnu.org/licenses/gpl-3.0.html)

El código y los archivos de compilación de la aplicación están en este repositorio. Para ejecutar la aplicación con versiones modificadas de Qt o PySide, crea el entorno de Python 3.12 x64 como indica el README y sustituye los paquetes de Qt/PySide/Shiboken por tus compilaciones compatibles en .venv. Ejecuta studio.py con ese intérprete. Para volver a empaquetar la aplicación con esas bibliotecas, ejecuta Compilar.cmd después de instalarlas. El instalador contiene el mismo ejecutable portable.

También se incluyen [CPython 3.12](https://docs.python.org/3.12/license.html), [NumPy 2.3.5](https://github.com/numpy/numpy/blob/v2.3.5/LICENSE.txt), [OpenCV y el paquete OpenCV Python 4.11](https://github.com/opencv/opencv-python#licensing), [Pillow 11.3.0](https://github.com/python-pillow/Pillow/blob/11.3.0/LICENSE), [PyPNG 0.20220715.0](https://github.com/drj11/pypng) y el cargador de [PyInstaller 6.16.0](https://pyinstaller.org/en/v6.16.0/license.html). Los metadatos de los paquetes instalados se incluyen en el portable.
