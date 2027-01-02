# Planes, Nequi y licencias BANXI

## Catálogo y límites

Los valores actuales de `banxi/plans.py` son referencias comerciales provisionales:

| Plan | Precio de referencia | Vigencia | Filas por archivo | PUC / revisión tributaria | Lotes sobre 15 MiB |
| --- | ---: | ---: | ---: | --- | --- |
| Demo / Piloto | $0 COP | 7 días | 100 | No / No | No |
| Contador Independiente | $14.900 semanal / $39.900 mensual | 7 / 30 días | 10.000 | Sí / Sí | Sí |
| PyME / Despacho | $34.900 semanal / $89.900 mensual | 7 / 30 días | 50.000 | Sí / Sí | Sí |

El umbral técnico recomendado para carga rápida sigue en 15 MiB y el máximo del archivo permanece en 100 MiB. Los lotes se aplican a la clasificación de filas pendientes.

## Configuración del servidor

Configura los valores fuera del repositorio. No agregues secretos a archivos fuente:

- `BANXI_NEQUI_NUMBER` y `BANXI_NEQUI_HOLDER_NAME`: datos que verá el cliente.
- `SUPABASE_URL` y `SUPABASE_SERVICE_ROLE_KEY`: activa el almacenamiento Supabase. También se aceptan los nombres heredados `BANXI_SUPABASE_URL` y `BANXI_SUPABASE_SERVICE_ROLE_KEY`. La clave de servicio debe permanecer solo en el servidor.
- `BANXI_RESEND_API_KEY` y opcionalmente `BANXI_MAIL_FROM`, o bien `BANXI_SMTP_HOST`, `BANXI_SMTP_PORT`, `BANXI_SMTP_USERNAME`, `BANXI_SMTP_PASSWORD` y `BANXI_MAIL_FROM`.

Sin configuración de Nequi se muestran textos neutrales. Sin Supabase las solicitudes y licencias usan memoria del proceso y se pierden al reiniciar. Sin credenciales de correo el mailer devuelve `dry_run` y no registra el código.

El SQL mínimo de Supabase está en [`../supabase/schema.sql`](../supabase/schema.sql). Estas tablas están preparadas para consultas del adaptador desde el servidor; agrega políticas administrativas antes de exponer una interfaz de aprobación.

## Revisión manual

1. El formulario registra correo, plan, referencia y estado `pending_manual_review`. Registrar el comprobante no activa el plan.
2. Una persona autorizada revisa el pago fuera de BANXI y llama a `banxi.billing.approve_payment_request(request_id, store)` con el adaptador configurado.
3. La aprobación cambia la solicitud a `approved`, crea la licencia activa con vencimiento según el plan y devuelve el código y la fecha. Luego se puede llamar `banxi.mailer.send_license_email(email, code, expires_at)`.
4. El acceso consulta la licencia en cada rerun. Si ya venció o su estado no es `active`, cierra la sesión y muestra la opción de renovación.

Los códigos de `BANXI_ACCESS_CODES` continúan funcionando como accesos estáticos heredados y no tienen una fecha de vencimiento gestionada por este módulo.
