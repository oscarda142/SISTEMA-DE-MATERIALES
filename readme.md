# 📦 Sistema de Suministros y Materiales - GAD Urcuquí

[![Python](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Flask-3.0+-green.svg)](https://flask.palletsprojects.com/)
[![MySQL](https://img.shields.io/badge/MySQL-8.0+-orange.svg)](https://www.mysql.com/)
[![Bootstrap](https://img.shields.io/badge/Bootstrap-5.0+-purple.svg)](https://getbootstrap.com/)

Sistema web integral para la gestión, control y trazabilidad de solicitudes de suministros y materiales del Gobierno Autónomo Descentralizado de San Miguel de Urcuquí.

---

## 📋 Tabla de Contenidos

1. [Descripción del Proyecto](#-descripción-del-proyecto)
2. [Características Principales](#-características-principales)
3. [Stack Tecnológico y Herramientas](#-stack-tecnológico-y-herramientas)
4. [Requisitos Previos](#-requisitos-previos)
5. [Instalación y Configuración](#-instalación-y-configuración)
6. [Base de Datos (MySQL Workbench)](#-base-de-datos-mysql-workbench)
7. [Estructura del Proyecto](#-estructura-del-proyecto)
8. [Flujo de Uso por Rol](#-flujo-de-uso-por-rol)
9. [Solución de Problemas Comunes](#-solución-de-problemas-comunes)
10. [Licencia y Créditos](#-licencia-y-créditos)

---

## Descripción del Proyecto

Este sistema automatiza el ciclo de vida completo de una solicitud de materiales: desde su creación por un funcionario, pasando por la aprobación del Director Administrativo, hasta la entrega física y descuento de inventario por parte del Bodeguero. Garantiza la trazabilidad total mediante registros de auditoría, vistas imprimibles de las solicitudes y control de stock en tiempo real.

---

## 🚀 Características Principales

- ✅ **Automatización de Datos:** Asignación automática del área del solicitante y captura de fecha/hora del sistema al crear la solicitud.
- ✅ **Correlativo Inteligente:** Generación automática de números de solicitud (ej: `SOL-2026-001`).
- ✅ **Trazabilidad Completa:** Registro exacto de quién aprobó (`FK_ID_USUARIO_APROBADO`) y quién entregó (`FK_ID_USUARIO_ENTREGA`), con sus respectivas marcas de tiempo.
- ✅ **Documentación Profesional:** Generación de PDFs individuales con logos institucionales y firmas (Solicitante, Director, Bodeguero).
- ✅ **Reportes Avanzados:** Exportación de listados filtrados a Excel (`.xlsx`) y PDF, respetando los permisos de cada rol.
- ✅ **Control de Inventario:** Descuento automático de stock y registro en el Kardex dentro de la transacción de entrega.
- ✅ **Seguridad:** Rutas protegidas con `@login_required`, manejo de sesiones y roles jerárquicos.

---

## 🛠️ Stack Tecnológico y Herramientas

| Categoría            | Tecnología / Herramienta                                               |
| -------------------- | ---------------------------------------------------------------------- |
| **Backend**          | Python 3.10+, Flask 3.0+                                                |
| **Frontend**         | HTML5, CSS3, JavaScript, Bootstrap 5, Bootstrap Icons                  |
| **Base de Datos**    | MySQL 8.0+                                                             |
| **Gestión de BD**    | **MySQL Workbench 8.0+** para administrar el esquema |
| **Librerías Python** | `Flask-MySQLdb`, `openpyxl` (para Excel), `python-dotenv`, `bcrypt`    |
| **Servidor**         | Werkzeug (Desarrollo) / Gunicorn o Waitress (Producción)               |

---

## 💻 Requisitos Previos

Antes de comenzar, asegúrate de tener instalado:

1. **Python 3.10 o superior** ([Descargar](https://www.python.org/downloads/))
2. **MySQL Server 8.0 o superior** ([Descargar](https://dev.mysql.com/downloads/mysql/))
3. **MySQL Workbench 8.0+** ([Descargar](https://dev.mysql.com/downloads/workbench/))
4. Un editor de código (VS Code, PyCharm, etc.)

---

## ⚙️ Instalación y Configuración

### Instalación en Windows

Desde la carpeta del proyecto, crea el entorno virtual si todavía no existe e instala las dependencias.

```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requeriments.txt
```

Configura las siguientes variables en el entorno del proceso o en un archivo `.env`. En Windows puedes guardarlo en `%LOCALAPPDATA%\GADUrcuqui\Suministros\.env`, fuera de la carpeta que sirve Laragon. Usa el puerto, el esquema y las credenciales de tu instalación de MySQL.

```dotenv
DB_HOST=127.0.0.1
DB_PORT=3306
DB_NAME=gad_urcuqui_solicitudes
DB_USER=root
DB_PASSWORD="tu_contraseña_de_mysql"
SECRET_KEY="tu_clave_aleatoria_de_flask"
```

Genera una clave de sesión con `python -c "import secrets; print(secrets.token_hex(32))"`. Mantén las credenciales fuera del código fuente. Si la aplicación se sirve con HTTPS, configura `SESSION_COOKIE_SECURE=true`.

### Base de datos y primer acceso

Si vas a instalar desde cero, restaura el respaldo de MySQL y ejecuta [la migración a personas](base_de_datos/migracion_personas.sql) una vez. Si ya existe la tabla `personas` con `PASSWORD_HASH` y los procedimientos `SP_CREAR_PERSONA` y `SP_OBTENER_CREDENCIAL_PERSONA`, la aplicación puede usar ese esquema.

Las cuentas del respaldo que tengan `PASSWORD_HASH` vacío necesitan una contraseña antes de iniciar sesión. Desde una consola con acceso a MySQL, asigna primero la del Alcalde activo o la de un Administrador activo. En el primer caso, usa el correo real del Alcalde en ambos argumentos. El comando solicita y confirma la contraseña sin mostrarla.

```powershell
.\venv\Scripts\python.exe -m flask --app app asignar-contrasena correo-del-alcalde@ejemplo.ec --responsable correo-del-alcalde@ejemplo.ec
```

Inicia Flask y abre `http://127.0.0.1:5000`.

```powershell
.\venv\Scripts\python.exe app.py
```

Desde **Personas**, Alcalde y Administrador pueden registrar cuentas, completar fechas de nacimiento, habilitar o deshabilitar cuentas y asignar contraseñas. Las contraseñas tienen un mínimo de 12 caracteres y un máximo de 72 bytes en UTF-8. El inicio de sesión requiere correo y contraseña.

Al registrar o editar una persona, completa sus datos de contacto y su fecha de nacimiento. Para actualizar la credencial de una cuenta existente, usa **Cambiar contraseña** en su ficha.

## Base de Datos (MySQL Workbench)

- `personas` guarda los datos, el rol, el área y el hash bcrypt. Los procedimientos de personas se encargan de las altas, las ediciones y los cambios de credencial.
- `solicitudes` y `detalle_solicitud` registran responsables, estados y cantidades. Las columnas históricas `FK_ID_USUARIO_*` referencian `personas.ID_PERSONA`.
- `materiales`, `kardex` y `auditoria` registran el inventario, los movimientos y sus responsables. Flask guarda los cambios de stock, los movimientos y la auditoría dentro de una transacción.

## Estructura del Proyecto

- `app.py` contiene las rutas y la lógica de Flask.
- `config.py` carga la configuración del entorno.
- `requeriments.txt` contiene las dependencias de Python.
- `base_de_datos/` contiene la migración de personas.
- `templates/` y `static/` contienen la interfaz, los estilos y los recursos.

## Flujo de Uso por Rol

1. El solicitante crea un borrador, agrega materiales y lo envía al Director. El sistema toma el área del perfil.
2. El Director revisa las solicitudes que tiene asignadas y decide si las aprueba o rechaza. Las aprobadas se asignan a un Bodeguero activo. Las solicitudes del propio Director se envían directamente a bodega al confirmar el borrador.
3. El Bodeguero registra entradas de stock y entrega las solicitudes aprobadas que tiene asignadas. Si falta stock, la solicitud queda aprobada y el inventario se conserva. Si la entrega se completa, se guarda el responsable, las cantidades y el Kardex.

Los listados y las exportaciones a Excel y a impresión o PDF usan los mismos permisos y filtros. Para guardar un PDF, abre la vista imprimible y elige **Guardar como PDF** en el navegador.

## Solución de Problemas Comunes

| Problema | Qué revisar |
| --- | --- |
| Error de conexión | Confirma que MySQL esté iniciado y que `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER` y `DB_PASSWORD` correspondan a la instalación. |
| La cuenta existente no entra | Confirma que la persona y su rol estén activos y que tenga una contraseña asignada. |
| No hay destinatario para una solicitud | Verifica que haya una persona activa con el rol Director o Bodeguero, según la etapa. |
| Una entrega no se completa | Revisa que la solicitud esté aprobada, corresponda al Bodeguero conectado y que haya stock suficiente de cada material. |

## Licencia y Créditos

Sistema de Suministros y Materiales del GAD de San Miguel de Urcuquí.
