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

La aplicación admite CSV y XLSX de hasta 15 MiB. Los archivos más grandes se rechazan; dividir movimientos para llamadas a Gemini no amplía el límite de carga ni procesa archivos grandes por lotes. El usuario selecciona las columnas de fecha, descripción y monto. Se reconocen CSV con coma o punto y coma, UTF-8 con BOM y codificación Latin-1. También se pueden saltar filas vacías o de portada institucional cuando se detecta una fila de encabezados con fecha, descripción y monto.

Los montos pueden usar los formatos COP comunes, como `$ 1.250.000,50` y `-$45.000`, además del formato internacional `1,250,000.00`. Se admiten fechas `DD/MM/YYYY` y `YYYY-MM-DD`; una fila con fecha inválida o monto no reconocido se reporta para revisión. Las filas con monto vacío se omiten.

## Privacidad

Antes de categorizar, la interfaz explica que las descripciones y los montos se enviarán a Google Gemini y pide aceptación explícita. No ejecutes la categorización si no cuentas con autorización para compartir esos datos.

## Revisión y exportación

El panel muestra ingresos, gastos, balance y cantidad de movimientos; permite filtrar por descripción, tipo y categoría, editar categorías y revisar alertas de signos que podrían ser inconsistentes. El informe Excel conserva montos con dos decimales, fechas sin hora, textos protegidos contra fórmulas y una hoja `Resumen` con fórmulas que Excel recalcula al editar movimientos.

### Prueba rápida y auditoría

En el Paso 01 puedes descargar un CSV de ejemplo o activar el modo demo. El demo crea cinco movimientos ficticios en memoria, asigna categorías localmente y no requiere Gemini ni una clave API; al desactivarlo vuelve el flujo normal de carga, que conserva el límite de 15 MiB. El estimador muestra horas aproximadas suponiendo un minuto manual por fila procesada.

`Soporte_Tecnico` mantiene sus columnas base y agrega un bloque con modos, reglas tributarias manuales, balance de partida doble, tamaño del archivo, advertencias de calidad y el aviso de revisión humana obligatoria. Archivos mayores a 10 MiB reciben una nota de revisión adicional; el tope de carga continúa en 15 MiB.

El modo PUC ofrece presets de ejemplo y carga/descarga de catálogos JSON por empresa. Los códigos configurados alimentan la referencia de movimientos, las propuestas y `Resumen_Valores`; valida cada cuenta con el plan de cuentas real. Los perfiles tributarios también se pueden importar/exportar como JSON, e incluyen municipio y régimen. Sus reglas son prellenados manuales pendientes de confirmación, nunca cálculos tributarios definitivos. Pauta digital, suscripciones SaaS/streaming y comidas pueden disparar alertas de revisión contable y posible no deducibilidad; estas alertas no son conclusiones fiscales.

La clasificación tiene cuatro capas: reglas locales para servicios, comisiones, arriendo, nómina, transporte, impuestos y gastos digitales/comidas; caché de descripciones normalizadas y separada por alcance; lotes configurables a Gemini para descripciones únicas pendientes; y `Otros gastos` como respaldo si no se consiente el envío, falta clave o Gemini falla. El lote se configura con `BANXI_GEMINI_BATCH_SIZE` (predeterminado 40) y el timeout con `BANXI_GEMINI_TIMEOUT_SECONDS` (predeterminado 20). El resumen de sesión y `Soporte_Tecnico` registran cuántas filas resolvió cada capa.

El selector de alcance habilita estos módulos reales:

- **Conciliación bancaria:** permite cargar un auxiliar adicional y comparar por fecha y monto, consumiendo cada movimiento una sola vez. No implementa tolerancias configurables ni conciliación difusa.
- **Asientos contables (PUC):** agrega referencias PUC orientativas y una propuesta de líneas débito/crédito. Las cuentas son genéricas y requieren revisión humana; no es un libro contable.
- **Revisión tributaria:** permite guardar tarifas y bases manuales para IVA, Retefuente y ReteICA y muestra su efecto propuesto. No infiere obligaciones ni calcula un motor tributario completo.

La plantilla empresarial con preservación de fórmulas aún no está implementada y no aparece como modo seleccionable. Los modos activos agregan contexto al prompt de Gemini para limitar afirmaciones sobre conciliación, cuentas PUC e impuestos; Gemini sigue devolviendo categorías y no calcula conciliaciones, asientos ni tributos. El Excel conserva las cinco hojas de la fase 1: `Movimientos`, `Resumen`, `Asientos_Contables`, `Soporte_Tecnico` y `Resumen_Valores`.

## Diagnóstico incremental contable y tributario

`banxi/config.py` contiene referencias PUC globales por categoría y `banxi/journal.py` usa contrapartidas genéricas para construir propuestas balanceadas. `app.py` guarda las tarifas configuradas en el estado de la sesión; todavía no hay perfiles persistentes por empresa ni parametrización de cuentas bancarias.

Para evolucionar este flujo sin reemplazarlo de una vez, conviene añadir primero un catálogo PUC por empresa (código, nombre, tipo, vigencia y categoría sugerida), conservando estas referencias como valores por defecto. Después se pueden guardar perfiles tributarios versionados por empresa con responsabilidades, tarifas, bases, vigencia y fuente de revisión. Cada asiento y cálculo debería registrar la versión aplicada y seguir marcado como propuesta pendiente de aprobación humana. Las tarifas actuales siguen siendo manuales.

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
