# Comparativa de Rendimiento: Implementación Recursiva vs. Iterativa (`selection_sort`)

Este repositorio contiene el entorno experimental, el código fuente y el análisis estadístico para evaluar y comparar el rendimiento temporal de las implementaciones **iterativa** y **recursiva** del algoritmo *Selection Sort*.

## Estructura del proyecto

* `algoritmo/selection_sort_iter.cc`: Implementación iterativa en C++.
* `algoritmo/selection_sort_rec.cc`: Implementación recursiva en C++.
* `makefile`: Archivo de compilación utilizado automáticamente por el controlador.
* `algoritmos.cnf`: Archivo de configuración con los parámetros de ejecución del experimento.
* `controlador.py`: Script principal que automatiza todo el proceso (compilación, ejecución de pruebas y medición de tiempos).
* `resultados_experimento_default.csv`: Dataset de referencia incluido en el repositorio para reproducir directamente el análisis estadístico.
* `selection.R`: Script en R con el análisis estadístico y modelado de los resultados.

## Requisitos previos

* Compilador de C++ (`g++`) y `make`
* Python 3
* R (opcional, para reproducir el análisis estadístico)
* Permisos de administrador (`sudo`) para la ejecución del controlador de mediciones.

## Ejecución

Para lanzar el experimento completo, ejecuta el script controlador con permisos de superusuario pasando el archivo de configuración como argumento (el propio script se encarga de compilar y ejecutar todo el proceso):

```bash
sudo python3 controlador.py algoritmos.cnf