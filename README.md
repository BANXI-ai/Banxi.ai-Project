# BANXI — Contador IA

Prototipo de asistente contable que prepara movimientos bancarios, propone categorías con Google Gemini y exporta un resumen a Excel.

## Requisitos

- Windows y Python 3.13.
- Dependencias fijadas en `requirements.txt` y `requirements-dev.txt`.
- Una clave Gemini configurada localmente en `.streamlit/secrets.toml` o en la variable de entorno `GEMINI_API_KEY`.

El archivo `.streamlit/secrets.toml.example` muestra el formato de configuración. Copia ese archivo como `.streamlit/secrets.toml` y completa la clave en tu máquina. El archivo real está excluido de Git.

## Acceso de membresía MVP

El dashboard permanece bloqueado hasta validar un código configurado en el entorno de despliegue. Define `BANXI_ACCESS_CODES` como una lista separada por comas o punto y coma, por ejemplo en PowerShell:

```powershell
$env:BANXI_ACCESS_CODES = "codigo-prueba-1,codigo-prueba-2"
```

En la nube, guarda `BANXI_ACCESS_CODES` en las variables de entorno del servicio o en Streamlit Secrets. No incluyas códigos de acceso en el código fuente.

## Preparar el entorno en Windows PowerShell

Si `.venv` aún no existe, créalo usando la ruta del Python 3.13 instalado. Si la ruta de instalación es la habitual:

```powershell
& "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe" -m venv .venv
```

Luego instala y ejecuta siempre con el intérprete del entorno virtual. Así no dependes de los alias globales `python` o `py` de Windows:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pip check
```

## Ejecutar las pruebas

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

## Iniciar Streamlit

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```

También puedes iniciar la aplicación haciendo doble clic en `INICIAR_BANXI.bat`.

## Archivos admitidos

La aplicación admite CSV y XLSX de hasta 15 MB. El usuario selecciona las columnas de fecha, descripción y monto. Se reconocen CSV con coma o punto y coma, UTF-8 con BOM y codificación Latin-1. También se pueden saltar filas vacías o de portada institucional cuando se detecta una fila de encabezados con fecha, descripción y monto.

Los montos pueden usar los formatos COP comunes, como `$ 1.250.000,50` y `-$45.000`, además del formato internacional `1,250,000.00`. Se admiten fechas `DD/MM/YYYY` y `YYYY-MM-DD`; una fila con fecha inválida o monto no reconocido se reporta para revisión. Las filas con monto vacío se omiten.

## Privacidad

Antes de categorizar, la interfaz explica que las descripciones y los montos se enviarán a Google Gemini y pide aceptación explícita. No ejecutes la categorización si no cuentas con autorización para compartir esos datos.

## Revisión y exportación

El panel muestra ingresos, gastos, balance y cantidad de movimientos; permite filtrar por descripción, tipo y categoría, editar categorías y revisar alertas de signos que podrían ser inconsistentes. El informe Excel conserva montos con dos decimales, fechas sin hora, textos protegidos contra fórmulas y una hoja `Resumen` con fórmulas que Excel recalcula al editar movimientos.

## Cambiar el modelo Gemini

El modelo predeterminado es `gemini-3.5-flash-lite`. Si Google informa que un modelo dejó de estar disponible, configura `BANXI_GEMINI_MODEL` antes de iniciar Streamlit. En PowerShell:

```powershell
$env:BANXI_GEMINI_MODEL = "gemini-3.5-flash"
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Usa un nombre que aparezca para tu clave en `client.models.list()` y que admita `generateContent`. Para volver al valor predeterminado, cierra esa sesión de PowerShell y abre otra sin definir la variable.

## Estructura

- `app.py`: interfaz Streamlit y estado visual.
- `banxi/config.py`: modelo, categorías, límites y lectura de configuración.
- `banxi/access.py`: códigos de membresía y estado de acceso por sesión.
- `banxi/ingestion.py`: lectura y validación inicial de CSV/XLSX.
- `banxi/validation.py`: normalización y validación de fechas y montos.
- `banxi/categorization.py`: integración con Gemini y validación de respuestas.
- `banxi/service.py`: coordinación de casos de uso y resumen.
- `banxi/export.py`: generación del informe Excel.
- `banxi/errors.py`: errores controlados del motor.
- `tests/`: pruebas automatizadas sin llamadas externas a Gemini.
