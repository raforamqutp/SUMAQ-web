# Informe Técnico: Continuidad del Servicio, Alta Disponibilidad (HA), Respaldos 3-2-1 y Recuperación ante Desastres (DRP) en SUMAQ

## 1. Resumen Ejecutivo

Este documento detalla la arquitectura e implementación técnica incorporada al sistema **SUMAQ Spa** para garantizar la **continuidad operativa**, la **alta disponibilidad (HA)** y la **recuperación ante desastres (DRP)** bajo lineamientos de **ISO 22301**, **ISO 27001**, **ISO 20000-1** e **ITIL v4**, respondiendo de forma directa a escenarios críticos de operación:

- ¿Qué ocurre si se desconecta una computadora cliente (recepción o cabina) o se corta el internet local?
- ¿Qué ocurre si falla el servidor principal de base de datos (`MySQL Master`)?
- ¿Qué ocurre ante un corte de energía eléctrica o corrupción/ransomware de datos?

---

## 2. ¿Cómo maneja nuestro sistema las fallas por detrás?

### 2.1. Escenario A: Se desconecta una computadora o se va el internet en Recepción / Cabinas

**Problema previo:** Si se perdía la conexión en medio de una operación, las peticiones HTTP fallaban inmediatamente y el usuario perdía los datos ingresados o podía duplicar registros al reintentar manualmente.

**Solución implementada (Patrón Outbox Offline + Idempotencia):**
1. **Cola Offline Persistente (`frontend/src/services/offlineQueue.ts`)**:
   - El interceptor de respuesta en `frontend/src/services/api.ts` detecta errores de red (`ERR_NETWORK`, `!error.response` o códigos de gateway `502/503/504`) en operaciones de escritura (`POST`, `PUT`, `PATCH`).
   - En lugar de perder la transacción, la guarda localmente en `localStorage` (`sumaq_offline_outbox_v1`) con un identificador único **`idempotencyKey` (UUID v4)**, marca de tiempo y payload completo, devolviendo estado controlado `202 Accepted (Offline Outbox)`.
2. **Banner de Contingencia en Tiempo Real (`frontend/src/components/NetworkStatusBanner.tsx`)**:
   - Montado globalmente en `frontend/src/App.tsx`.
   - Muestra automáticamente el estado *"Sin conexión — Modo Contingencia Offline activo"* y el conteo de operaciones en espera.
   - Al regresar la red (`window` evento `'online'` o verificación periódica cada 15 segundos), ejecuta `flushOfflineOutbox()` enviando las operaciones pendientes en orden cronológico.
3. **Middleware de Idempotencia en Backend (`backend/apps/common/idempotency.py`)**:
   - Todo `POST`/`PUT`/`PATCH` desde `apiClient` incluye el header `X-Idempotency-Key`.
   - Si una petición se cortó justo después de que el servidor la procesara y la terminal la reintenta al reconectarse, `IdempotencyMiddleware` consulta en Redis (`sumaq_idemp:<method>:<path>:<key>`) y devuelve la respuesta original almacenada (24 h de TTL) **sin duplicar reservas, cobros POS ni tickets**.

---

### 2.2. Escenario B: Se cae el nodo principal de Base de Datos (`MySQL Master 3308`)

**Problema previo:** `settings.py` solo definía una conexión `'default'` apuntando a `mysql-master`. Si el Master fallaba, toda la aplicación dejaba de responder aunque la réplica `mysql-slave (3309)` estuviera activa.

**Solución implementada (Multi-DB + `PrimaryReplicaRouter`):**
1. **Doble conexión en `backend/config/settings.py`**:
   - `'default'` $\to$ `mysql-master` (lectura y escritura, `CONN_MAX_AGE=60`, `connect_timeout=3`).
   - `'replica'` $\to$ `mysql-slave` (réplica sincronizada por binlog en tiempo real).
2. **Router Automático con Health Probe (`backend/config/db_router.py`)**:
   - `PrimaryReplicaRouter.db_for_read()` verifica mediante `is_master_available()` (con caché de 5 segundos para no penalizar el rendimiento) si `mysql-master` responde por socket TCP.
   - Si el Master cae, **todas las lecturas conmutan automáticamente a `'replica'` (`mysql-slave`)**, permitiendo que recepcionistas, terapeutas y administración sigan consultando agenda, historial y reportes sin caída total del servicio.
   - `db_for_write()` mantiene las escrituras apuntando a `'default'` para preservar consistencia transaccional y evitar *split-brain*.

---

### 2.3. Escenario C: Se va la energía eléctrica o ocurre un ataque / corrupción de datos

1. **Continuidad ante Corte Eléctrico**:
   - La arquitectura híbrida contempla UPS local para el router y terminales POS (manteniendo conectividad mínima) mientras el backend/portal web corre en infraestructura en la nube (**Azure VM**) con `restart: always` en Docker y persistencia AOF (`--appendonly yes`) en Redis.
2. **Estrategia de Respaldos Regla 3-2-1 (`backend/apps/ti/continuity.py`)**:
   - **3 copias** generadas automáticamente en cada respaldo (`run_321_backup()`):
     1. Copia 1 (Primaria local): `database/backups/primary/`
     2. Copia 2 (Medio espejo secundario): `database/backups/secondary_mirror/`
     3. Copia 3 (Externa / Off-site): `database/backups/offsite_cloud_sync/` junto con su manifiesto JSON.
   - **Cifrado y Hash de Integridad**: Cada archivo `.json.gz.enc` se comprime con `gzip`, se protege criptográficamente con clave derivada de `SECRET_KEY` y se firma con **SHA-256** almacenado en la tabla `ti_continuidad_respaldos`.
   - **Validación Periódica / Dry-Run Restore (`verify_and_dry_run_restore()`)**: Verifica que existan las 3 copias, recalcula el SHA-256 para descartar manipulación/ransomware, descifra y descomprime en memoria validando la integridad de los registros sin tocar la base productiva.
   - También disponible vía comando CLI para automatización con cron/tareas programadas:
     ```bash
     python manage.py run_backup_321 --tipo COMPLETO --verify
     ```

---

## 3. Indicadores RTO, RPO y Servicios Críticos Definidos

| Servicio Crítico | Criticidad | RTO (Tiempo Máx. Recuperación) | RPO (Pérdida Máx. Datos) | Estrategia Técnica |
| :--- | :--- | :--- | :--- | :--- |
| **Base de Datos MySQL (3308 / 3309)** | Crítica | 1 hora | 15 min | Replicación Master-Slave + `PrimaryReplicaRouter` + Respaldos 3-2-1 |
| **Caja POS & Cobros / Boletas** | Crítica | 30 min | 5 min | Cola Offline Outbox + `X-Idempotency-Key` anti-duplicados |
| **API Backend Django REST** | Alta | 1 hora | 15 min | Docker `restart: always` + Healthcheck + `IdempotencyMiddleware` |
| **Portal Web & Reservas** | Alta | 2 horas | 30 min | Proxy Nginx + Sitio alterno Azure VM + Caché operativa |
| **Autenticación JWT & Redis** | Alta | 30 min | 15 min | Redis AOF persistente + fallback `LocMemCache` |

---

## 4. Centro de Continuidad & DRP en `/ti`

En el portal técnico (`/ti` $\to$ pestaña **`Continuidad & DRP`**) se implementó una consola operativa conectada al backend (`/api/ti/continuity/`):

- **Endpoints implementados (`backend/apps/ti/urls.py` y `views.py`)**:
  - `GET /api/ti/continuity/overview/`: Estado en vivo del clúster (`Master`, `Slave`, `Seconds_Behind_Master`, `Redis`, `Router HA`), KPIs RTO/RPO, respaldos 3-2-1, simulacros, runbook de 8 pasos y matriz de respuesta ante desastres.
  - `POST /api/ti/continuity/backup/`: Genera respaldo completo o incremental aplicando la Regla 3-2-1.
  - `POST /api/ti/continuity/verify-restore/`: Verifica SHA-256 de las 3 copias y ejecuta un *dry-run restore*.
  - `POST /api/ti/continuity/simulate-drill/`: Ejecuta pruebas controladas (*Corte de Internet/Cola Offline*, *Falla Master BD/Failover*, *Corte Eléctrico/Sitio Alterno*, *Validación SHA-256*), guardando el resultado en `ti_drp_simulacros` y registrando un evento de auditoría en `ti_eventos_monitoreo`.

---

## 5. Archivos Creados y Modificados

- **Backend**:
  - `backend/config/db_router.py` (Nuevo): `PrimaryReplicaRouter` e `is_master_available()`.
  - `backend/apps/common/idempotency.py` (Nuevo): `IdempotencyMiddleware` con `X-Idempotency-Key`.
  - `backend/config/settings.py`: Configuración multi-BD (`default` + `replica`), `DATABASE_ROUTERS`, middleware y headers CORS.
  - `backend/apps/ti/models.py` + `migrations/0006_continuitybackuprecord_drpdrillevent.py`: Modelos `ContinuityBackupRecord` y `DrpDrillEvent`.
  - `backend/apps/ti/continuity.py` (Nuevo): Motor de respaldos 3-2-1, dry-run restore, estado del clúster HA y simulador DRP.
  - `backend/apps/ti/management/commands/run_backup_321.py` (Nuevo): Comando CLI para respaldos programados.
  - `backend/apps/ti/views.py` y `urls.py`: `ContinuityViewSet`.
  - `backend/tests/test_ti_servicedesk.py`: Pruebas unitarias de idempotencia y ciclo completo de continuidad 3-2-1/DRP.
- **Frontend**:
  - `frontend/src/services/offlineQueue.ts` (Nuevo): Cola Outbox persistente en navegador.
  - `frontend/src/services/api.ts`: Interceptores de `X-Idempotency-Key`, captura offline `202` y `flushOfflineOutbox()`.
  - `frontend/src/components/NetworkStatusBanner.tsx` (Nuevo) y `frontend/src/App.tsx`: Banner global de contingencia y sincronización automática.
  - `frontend/src/types/tickets.ts`, `frontend/src/services/ticketStore.ts` y `frontend/src/pages/ti/TIPortalPage.tsx`: Nueva pestaña **Continuidad & DRP**.
