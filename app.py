import io
import re
import secrets
from datetime import date, datetime
from decimal import Decimal
from functools import wraps

import bcrypt
import click
import openpyxl
from flask import (
    Flask,
    abort,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    session,
    jsonify,
    send_file,
)
from flask_mysqldb import MySQL
from MySQLdb import Error as DatabaseError
from openpyxl.styles import Font, Alignment, PatternFill

from config import Config

app = Flask(__name__)
app.config.from_object(Config)

mysql = MySQL(app)

ROLES_PERSONAS = ("Alcalde", "Administrador")
EMAIL = re.compile(r"[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+")


@app.context_processor
def formulario_seguro():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return {"csrf_token": session["csrf_token"]}


@app.before_request
def verificar_formulario():
    if request.method == "POST":
        token = session.get("csrf_token", "")
        recibido = request.form.get("csrf_token", "")
        if not token or not recibido.isascii() or not secrets.compare_digest(token, recibido):
            abort(400, "El formulario venció. Recargue la página e inténtelo de nuevo.")


def campos_faltantes(*nombres):
    return {nombre: "Falta completar este campo" for nombre in nombres if not request.form.get(nombre, "").strip()}


def cargar_perfil(cursor, persona_id):
    cursor.execute(
        """SELECT v.ID_PERSONA, v.NOMBRE_COMPLETO, v.NOMBRE_ROL,
                  v.PUEDE_SOLICITAR, v.NOMBRE_AREA,
                  SHA2(p.PASSWORD_HASH, 256) AS MARCA_CREDENCIAL
           FROM v_personas_completas v
           JOIN personas p ON p.ID_PERSONA = v.ID_PERSONA
           JOIN roles r ON r.ID_ROL = v.FK_ID_ROL
           WHERE v.ID_PERSONA = %s AND v.ACTIVO = TRUE AND r.ACTIVO = TRUE AND p.PASSWORD_HASH IS NOT NULL""",
        (persona_id,),
    )
    return cursor.fetchone()


def actualizar_sesion(persona):
    session.update(
        persona_id=persona["ID_PERSONA"],
        nombre_persona=persona["NOMBRE_COMPLETO"],
        rol=persona["NOMBRE_ROL"],
        area=persona["NOMBRE_AREA"],
        puede_solicitar=bool(persona["PUEDE_SOLICITAR"]),
        marca_credencial=persona["MARCA_CREDENCIAL"],
    )

# ============================================================
# DECORADOR: LOGIN REQUERIDO
# ============================================================


def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        persona_id = session.get("persona_id")
        if persona_id is None:
            flash("Debe iniciar sesión para acceder a esta página", "warning")
            return redirect(url_for("login"))
        try:
            with mysql.connection.cursor() as cursor:
                persona = cargar_perfil(cursor, persona_id)
        except DatabaseError:
            app.logger.exception("No se pudo cargar la sesión")
            abort(503, "La base de datos no está disponible.")
        if not persona or session.get("marca_credencial") != persona["MARCA_CREDENCIAL"]:
            session.clear()
            flash("La sesión terminó. Inicie sesión nuevamente.", "warning")
            return redirect(url_for("login"))
        actualizar_sesion(persona)
        return f(*args, **kwargs)

    return decorated_function


def requiere_rol(*roles):
    def decorar(f):
        @login_required
        @wraps(f)
        def comprobar(*args, **kwargs):
            if session["rol"] not in roles:
                abort(403)
            return f(*args, **kwargs)

        return comprobar

    return decorar


# ============================================================
# RUTAS DE AUTENTICACIÓN
# ============================================================


@app.route("/")
def index():
    if "persona_id" in session:
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "").encode("utf-8")
        errores = campos_faltantes("email", "password")
        if not EMAIL.fullmatch(email) or len(email) > 100:
            errores.setdefault("email", "Ingrese un correo electrónico válido")
        if len(password) > 72:
            errores["password"] = "La contraseña admite hasta 72 bytes"
        if errores:
            return render_template("login.html", email=email, errores=errores)

        try:
            persona = None
            with mysql.connection.cursor() as cursor:
                cursor.callproc("SP_OBTENER_CREDENCIAL_PERSONA", (email,))
                credencial = cursor.fetchone()
                if credencial and bcrypt.checkpw(password, credencial["PASSWORD_HASH"].encode("ascii")):
                    persona = cargar_perfil(cursor, credencial["ID_PERSONA"])
                if persona:
                    cursor.execute("UPDATE personas SET FECHA_ULTIMO_ACCESO = NOW() WHERE ID_PERSONA = %s",
                                   (persona["ID_PERSONA"],))
                    mysql.connection.commit()
            if persona:
                session.clear()
                actualizar_sesion(persona)
                flash(f'Bienvenido, {persona["NOMBRE_COMPLETO"]}', "success")
                return redirect(url_for("dashboard"))
            flash("Correo o contraseña incorrectos. Si necesita una credencial, contacte a administración.", "danger")
        except ValueError:
            flash("Correo o contraseña incorrectos. Contacte a administración.", "danger")
        except DatabaseError:
            app.logger.exception("Error de base de datos al iniciar sesión")
            flash("No se pudo iniciar sesión en este momento", "danger")
        return render_template("login.html", email=email)

    return render_template("login.html")


@app.route("/dashboard")
@login_required
def dashboard():
    persona_id = session["persona_id"]
    with mysql.connection.cursor() as cursor:
        pendientes = contar_notificaciones(cursor, incluir_aprobadas=False)["pendientes"]
        cursor.execute(
            """SELECT COUNT(*) AS aprobadas FROM solicitudes WHERE ESTADO = 'APROBADA'
               AND %s IN (FK_ID_USUARIO_SOLICITANTE, FK_ID_USUARIO_DESTINATARIO, FK_ID_USUARIO_APROBADO)""",
            (persona_id,),
        )
        aprobadas = cursor.fetchone()["aprobadas"]
        cursor.execute("""SELECT COUNT(*) AS total,
                                 COUNT(CASE WHEN STOCK_ACTUAL <= STOCK_MINIMO THEN 1 END) AS critico
                          FROM materiales WHERE ACTIVO = TRUE""")
        stock = cursor.fetchone()
    return render_template("dashboard.html", solicitudes_pendientes=pendientes, solicitudes_aprobadas=aprobadas,
                           stock_critico=stock["critico"], total_materiales=stock["total"])


@app.post("/logout")
def logout():
    session.clear()
    flash("Sesión cerrada correctamente", "success")
    return redirect(url_for("login"))


# ============================================================
# MÓDULO: MATERIALES
# ============================================================


@app.route("/materiales")
@requiere_rol("Bodeguero")
def materiales():
    page = max(1, request.args.get("page", 1, type=int))
    per_page = 10
    search = request.args.get("search", "").strip()
    categoria = request.args.get("categoria", "").strip()
    nivel_stock = request.args.get("nivel_stock", "").strip()

    try:
        with mysql.connection.cursor() as cursor:
            cursor.callproc("SP_CONTAR_MATERIALES", (search, categoria, nivel_stock, 0))
            cursor.execute("SELECT @_SP_CONTAR_MATERIALES_3 AS total")
            total = cursor.fetchone()["total"]

            offset = (page - 1) * per_page
            cursor.callproc("SP_LISTAR_MATERIALES", (search, categoria, nivel_stock, per_page, offset))
            materiales_list = cursor.fetchall()

            cursor.execute("""SELECT DISTINCT CATEGORIA FROM materiales WHERE ACTIVO = TRUE
                              AND CATEGORIA IS NOT NULL ORDER BY CATEGORIA""")
            categorias = cursor.fetchall()

        total_pages = (total + per_page - 1) // per_page

        return render_template(
            "materiales.html",
            materiales=materiales_list,
            page=page,
            total_pages=total_pages,
            total=total,
            search=search,
            categoria=categoria,
            nivel_stock=nivel_stock,
            categorias=categorias,
        )
    except DatabaseError:
        app.logger.exception("Error al consultar los materiales")
        flash("No se pudo consultar los materiales", "danger")
        return render_template(
            "materiales.html",
            materiales=[],
            page=1,
            total_pages=0,
            total=0,
            search="",
            categoria="",
            nivel_stock="",
            categorias=[],
        )


@app.route("/materiales/nuevo", methods=["GET", "POST"])
@requiere_rol("Bodeguero")
def material_nuevo():
    return formulario_material()


@app.route("/materiales/editar/<int:id>", methods=["GET", "POST"])
@requiere_rol("Bodeguero")
def material_editar(id):
    return formulario_material(id)


def formulario_material(material_id=None):
    conexion = mysql.connection
    errores = {}
    with conexion.cursor() as cursor:
        material = {"STOCK_ACTUAL": 0, "PRECIO_UNITARIO": "0.00"}
        if material_id is not None:
            cursor.execute("SELECT * FROM materiales WHERE ID_MATERIAL = %s AND ACTIVO = TRUE", (material_id,))
            material = cursor.fetchone()
            if not material:
                abort(404)

        unidad_anterior = material.get("UNIDAD_MEDIDA")
        stock_referencia = material.get("STOCK_ACTUAL") or 0
        if request.method == "POST":
            campos = ("CODIGO", "DESCRIPCION", "CATEGORIA", "UNIDAD_MEDIDA", "STOCK_ACTUAL", "PRECIO_UNITARIO")
            material.update({campo: request.form.get(campo.lower(), "").strip() for campo in campos})
            material["CODIGO"] = material["CODIGO"].upper()
            errores = campos_faltantes(*(campo.lower() for campo in campos))
        if request.method == "POST" and not errores:
            try:
                if not 3 <= len(material["CODIGO"]) <= 50 or not 5 <= len(material["DESCRIPCION"]) <= 200:
                    raise ValueError("Ingrese un código de 3 a 50 caracteres y una descripción de 5 a 200")
                if not 1 <= len(material["CATEGORIA"]) <= 100 or not 1 <= len(material["UNIDAD_MEDIDA"]) <= 50:
                    raise ValueError("Ingrese una categoría de hasta 100 caracteres y una unidad de hasta 50")
                stock = request.form.get("stock_actual", type=int)
                if stock is None or not 0 <= stock <= 2147483647:
                    raise ValueError("Ingrese un stock entero válido, mayor o igual a cero")
                if not re.fullmatch(r"[0-9]{1,8}(?:[.][0-9]{1,2})?", material["PRECIO_UNITARIO"]):
                    raise ValueError("Ingrese un precio no negativo con hasta ocho enteros y dos decimales")
                precio = Decimal(material["PRECIO_UNITARIO"])
                datos = (material["CODIGO"], material["DESCRIPCION"], material["CATEGORIA"], material["UNIDAD_MEDIDA"], precio)

                if material_id is None:
                    cursor.execute(
                        """INSERT INTO materiales (CODIGO, DESCRIPCION, CATEGORIA, UNIDAD_MEDIDA, PRECIO_UNITARIO, STOCK_ACTUAL)
                           VALUES (%s, %s, %s, %s, %s, 0)""", datos,
                    )
                    nuevo_id = cursor.lastrowid
                    if stock:
                        registrar_movimiento(cursor, nuevo_id, "ENTRADA", stock, "Stock inicial")
                    registrar_auditoria(cursor, "CREAR_MATERIAL", "materiales", nuevo_id, "Material registrado")
                else:
                    stock_del_formulario = request.form.get("stock_referencia", type=int)
                    cursor.execute("SELECT STOCK_ACTUAL FROM materiales WHERE ID_MATERIAL = %s AND ACTIVO = TRUE FOR UPDATE",
                                   (material_id,))
                    vigente = cursor.fetchone()
                    if not vigente:
                        abort(404)
                    stock_referencia = vigente["STOCK_ACTUAL"] or 0
                    if stock_del_formulario is None or (stock != stock_del_formulario and stock_referencia != stock_del_formulario):
                        raise ValueError(f"El stock cambió a {stock_referencia}. Revise el ajuste antes de guardar.")
                    cursor.execute(
                        """UPDATE materiales SET CODIGO = %s, DESCRIPCION = %s, CATEGORIA = %s,
                                  UNIDAD_MEDIDA = %s, PRECIO_UNITARIO = %s WHERE ID_MATERIAL = %s""",
                        (*datos, material_id),
                    )
                    if stock != stock_del_formulario:
                        registrar_movimiento(cursor, material_id, "AJUSTE", stock - stock_referencia,
                                             "Ajuste desde ficha de material")
                    registrar_auditoria(cursor, "EDITAR_MATERIAL", "materiales", material_id, "Material actualizado")
                conexion.commit()
                flash("Material guardado", "success")
                return redirect(url_for("materiales"))
            except ValueError as error:
                conexion.rollback()
                flash(str(error), "danger")
            except DatabaseError as error:
                conexion.rollback()
                if error.args[0] == 1062:
                    flash("El código del material ya existe", "danger")
                else:
                    app.logger.exception("Error al guardar el material")
                    flash("No se pudo guardar el material", "danger")

    return render_template("material_form.html", material=material, unidad_anterior=unidad_anterior,
                           stock_referencia=stock_referencia, errores=errores,
                           action="editar" if material_id is not None else "crear")


@app.post("/materiales/eliminar/<int:id>")
@requiere_rol("Bodeguero")
def material_eliminar(id):
    def desactivar(cursor):
        cursor.execute("SELECT ACTIVO FROM materiales WHERE ID_MATERIAL = %s FOR UPDATE", (id,))
        material = cursor.fetchone()
        if not material:
            abort(404)
        if not material["ACTIVO"]:
            raise ValueError("El material ya está inactivo")
        cursor.execute("SELECT 1 FROM detalle_solicitud WHERE FK_ID_MATERIAL = %s LIMIT 1 FOR SHARE", (id,))
        if cursor.fetchone():
            raise ValueError("El material tiene solicitudes asociadas")
        cursor.execute("UPDATE materiales SET ACTIVO = FALSE WHERE ID_MATERIAL = %s", (id,))
        registrar_auditoria(cursor, "ELIMINAR_MATERIAL", "materiales", id, "Material marcado como inactivo")

    ejecutar_operacion(desactivar, "Material desactivado")
    return redirect(url_for("materiales"))


# ============================================================
# MÓDULO: PERSONAS
# ============================================================


def hash_contrasena(password):
    if not password.strip():
        raise ValueError("Ingrese una contraseña")
    encoded = password.encode("utf-8")
    if len(password) < 12 or len(encoded) > 72:
        raise ValueError("La contraseña debe tener al menos 12 caracteres y ocupar hasta 72 bytes")
    return bcrypt.hashpw(encoded, bcrypt.gensalt()).decode("ascii")


@app.cli.command("asignar-contrasena")
@click.argument("correo")
@click.option("--responsable", required=True, help="Correo de la persona administradora que autoriza el cambio.")
def asignar_contrasena(correo, responsable):
    """Establece una credencial desde la consola de administración."""
    try:
        password_hash = hash_contrasena(click.prompt("Nueva contraseña", hide_input=True, confirmation_prompt=True))
        with mysql.connection.cursor() as cursor:
            cursor.execute("SELECT ID_PERSONA FROM personas WHERE EMAIL = %s", (correo.strip(),))
            persona = cursor.fetchone()
            cursor.execute(
                """SELECT ID_PERSONA FROM v_personas_completas v
                   JOIN roles r ON r.ID_ROL = v.FK_ID_ROL
                   WHERE v.EMAIL = %s AND v.ACTIVO = TRUE AND r.ACTIVO = TRUE
                     AND r.NOMBRE_ROL IN %s""",
                (responsable.strip(), ROLES_PERSONAS),
            )
            autoriza = cursor.fetchone()
            if not persona or not autoriza:
                raise ValueError("Verifique los correos y que el responsable sea administrador activo")
            cursor.callproc("SP_CAMBIAR_PASSWORD_PERSONA", (persona["ID_PERSONA"], password_hash, autoriza["ID_PERSONA"]))
            mysql.connection.commit()
    except ValueError as error:
        raise click.ClickException(str(error)) from error
    except DatabaseError as error:
        raise click.ClickException("No se pudo guardar la credencial. Revise la conexión y la migración de personas.") from error
    click.echo("Contraseña asignada.")


@app.get("/usuarios")
@app.get("/personas")
@requiere_rol(*ROLES_PERSONAS)
def personas():
    with mysql.connection.cursor() as cursor:
        cursor.callproc("SP_LISTAR_PERSONAS")
        registros = cursor.fetchall()
    return render_template("personas.html", personas=registros)


@app.route("/usuarios/nuevo", methods=["GET", "POST"])
@app.route("/personas/nueva", methods=["GET", "POST"])
@requiere_rol(*ROLES_PERSONAS)
def persona_nueva():
    return formulario_persona()


@app.route("/usuarios/editar/<int:id>", methods=["GET", "POST"])
@app.route("/personas/editar/<int:id>", methods=["GET", "POST"])
@requiere_rol(*ROLES_PERSONAS)
def persona_editar(id):
    return formulario_persona(id)


@app.post("/personas/editar/<int:id>/contrasena")
@requiere_rol(*ROLES_PERSONAS)
def persona_cambiar_contrasena(id):
    try:
        password_hash = hash_contrasena(request.form.get("password", ""))
    except ValueError as error:
        errores = campos_faltantes("password") or {"password": str(error)}
        return formulario_persona(id, errores)

    def cambiar(cursor):
        cursor.callproc("SP_CAMBIAR_PASSWORD_PERSONA", (id, password_hash, session["persona_id"]))

    if ejecutar_operacion(cambiar, "Contraseña actualizada") and id == session["persona_id"]:
        session.clear()
        flash("Contraseña actualizada. Inicie sesión con la nueva contraseña.", "success")
        return redirect(url_for("login"))
    return redirect(url_for("persona_editar", id=id))


def formulario_persona(persona_id=None, errores_contrasena=None):
    persona = {"ACTIVO": True}
    errores = errores_contrasena or {}
    with mysql.connection.cursor() as cursor:
        if persona_id is not None:
            cursor.callproc("SP_OBTENER_PERSONA", (persona_id,))
            persona = cursor.fetchone()
            if not persona:
                abort(404)

        cursor.execute("SELECT ID_ROL, NOMBRE_ROL FROM roles WHERE ACTIVO = TRUE OR ID_ROL = %s ORDER BY NOMBRE_ROL",
                       (persona.get("FK_ID_ROL"),))
        roles = cursor.fetchall()
        cursor.execute("SELECT ID_AREA, NOMBRE_AREA FROM areas WHERE ACTIVO = TRUE OR ID_AREA = %s ORDER BY NOMBRE_AREA",
                       (persona.get("FK_ID_AREA"),))
        areas = cursor.fetchall()

        if request.method == "POST" and errores_contrasena is None:
            persona.update({campo: request.form.get(campo.lower(), "").strip()
                            for campo in ("NOMBRES", "APELLIDOS", "CARGO", "EMAIL", "FECHA_NACIMIENTO", "TELEFONO", "CELULAR")})
            persona["FK_ID_ROL"] = request.form.get("fk_id_rol", type=int)
            persona["FK_ID_AREA"] = request.form.get("fk_id_area", type=int)
            persona["ACTIVO"] = 1 if persona_id is None else request.form.get("activo", type=int)
            campos = ("nombres", "apellidos", "cargo", "email", "fecha_nacimiento", "telefono", "celular", "fk_id_rol", "fk_id_area")
            errores = campos_faltantes(*campos, "password" if persona_id is None else "activo")
        if request.method == "POST" and not errores:
            try:
                if any(not 1 <= len(persona[campo]) <= 100 for campo in ("NOMBRES", "APELLIDOS", "CARGO")):
                    raise ValueError("Ingrese nombres, apellidos y cargo de hasta 100 caracteres")
                if len(persona["EMAIL"]) > 100 or not EMAIL.fullmatch(persona["EMAIL"]):
                    raise ValueError("Ingrese un correo electrónico válido de hasta 100 caracteres")
                if any(not 1 <= len(persona[campo]) <= 20 for campo in ("TELEFONO", "CELULAR")):
                    raise ValueError("Ingrese el teléfono y el celular de hasta 20 caracteres cada uno")
                try:
                    fecha_nacimiento = date.fromisoformat(persona["FECHA_NACIMIENTO"])
                except ValueError as error:
                    raise ValueError("Ingrese una fecha de nacimiento válida") from error
                if fecha_nacimiento > date.today():
                    raise ValueError("La fecha de nacimiento no puede ser futura")
                if persona["FK_ID_ROL"] not in {rol["ID_ROL"] for rol in roles}:
                    raise ValueError("Seleccione un rol válido")
                if persona["FK_ID_AREA"] not in {area["ID_AREA"] for area in areas}:
                    raise ValueError("Seleccione un área válida")
                if persona["ACTIVO"] not in (0, 1):
                    raise ValueError("Seleccione si la cuenta está activa o inactiva")
                if persona_id == session["persona_id"]:
                    rol_elegido = next(rol["NOMBRE_ROL"] for rol in roles if rol["ID_ROL"] == persona["FK_ID_ROL"])
                    if not persona["ACTIVO"] or rol_elegido not in ROLES_PERSONAS:
                        raise ValueError("Su cuenta debe permanecer activa con un rol de administración")

                datos = (persona["NOMBRES"], persona["APELLIDOS"], persona["CARGO"], persona["EMAIL"], fecha_nacimiento)
                contacto = (persona["TELEFONO"], persona["CELULAR"], persona["FK_ID_ROL"], persona["FK_ID_AREA"])
                if persona_id is None:
                    password_hash = hash_contrasena(request.form.get("password", ""))
                    cursor.callproc("SP_CREAR_PERSONA", (*datos, password_hash, *contacto, session["persona_id"]))
                    while cursor.nextset():
                        pass
                else:
                    cursor.callproc("SP_EDITAR_PERSONA", (persona_id, *datos, *contacto, persona["ACTIVO"], session["persona_id"]))
                mysql.connection.commit()
                flash("Persona guardada correctamente", "success")
                return redirect(url_for("personas"))
            except ValueError as error:
                flash(str(error), "danger")
            except DatabaseError as error:
                mysql.connection.rollback()
                if error.args[0] == 1644:
                    flash(error.args[1], "danger")
                else:
                    app.logger.exception("Error al guardar la persona")
                    flash("No se pudo guardar la persona", "danger")

    return render_template("persona_form.html", persona=persona, persona_id=persona_id,
                           roles=roles, areas=areas, fecha_actual=date.today(), errores=errores)


# ============================================================
# MÓDULO: SOLICITUDES
# ============================================================


def filtros_solicitudes():
    filtros = {campo: request.args.get(campo, "").strip()
               for campo in ("search", "estado", "fecha_inicio", "fecha_fin")}
    for campo in ("fecha_inicio", "fecha_fin"):
        if filtros[campo]:
            try:
                filtros[campo] = date.fromisoformat(filtros[campo]).isoformat()
            except ValueError:
                abort(400, "Ingrese fechas válidas para filtrar las solicitudes.")
    if filtros["fecha_inicio"] and filtros["fecha_fin"] and filtros["fecha_fin"] < filtros["fecha_inicio"]:
        abort(400, "La fecha final debe ser igual o posterior a la inicial.")
    return filtros


def consultar_solicitudes(cursor, filtros, *, cantidad=None, offset=0):
    persona_id = session["persona_id"]
    rol = session["rol"]
    if rol == "Director":
        condiciones = ["(s.ESTADO <> 'BORRADOR' OR s.FK_ID_USUARIO_SOLICITANTE = %s)"]
    elif rol == "Bodeguero":
        condiciones = ["s.ESTADO IN ('APROBADA', 'ENTREGADA') AND s.FK_ID_USUARIO_DESTINATARIO = %s"]
    else:
        condiciones = ["s.FK_ID_USUARIO_SOLICITANTE = %s"]
    params = [persona_id]

    if filtros["search"]:
        condiciones.append("(s.NUMERO_SOLICITUD LIKE %s OR v.SOLICITANTE LIKE %s)")
        termino = f'%{filtros["search"]}%'
        params.extend((termino, termino))
    for campo, condicion in (
        ("estado", "s.ESTADO = %s"),
        ("fecha_inicio", "s.FECHA_SOLICITUD >= %s"),
        ("fecha_fin", "s.FECHA_SOLICITUD <= %s"),
    ):
        if filtros[campo]:
            condiciones.append(condicion)
            params.append(filtros[campo])

    origen = "FROM solicitudes s JOIN v_solicitudes_completas v ON v.ID_SOLICITUD = s.ID_SOLICITUD WHERE "
    origen += " AND ".join(condiciones)
    total = None
    if cantidad is not None:
        cursor.execute("SELECT COUNT(*) AS total " + origen, params)
        total = cursor.fetchone()["total"]
    sql = "SELECT s.*, v.SOLICITANTE, v.DESTINATARIO, v.PERIODO " + origen
    sql += " ORDER BY s.FECHA_SOLICITUD DESC, s.ID_SOLICITUD DESC"
    if cantidad is not None:
        sql += " LIMIT %s OFFSET %s"
        params.extend((cantidad, offset))
    cursor.execute(sql, params)
    return cursor.fetchall(), total


@app.get("/solicitudes")
@login_required
def solicitudes():
    filtros = filtros_solicitudes()
    page = max(1, request.args.get("page", 1, type=int))
    per_page = 10
    with mysql.connection.cursor() as cursor:
        registros, total = consultar_solicitudes(cursor, filtros, cantidad=per_page, offset=(page - 1) * per_page)
    return render_template("solicitudes.html", solicitudes=registros, page=page,
                           total_pages=(total + per_page - 1) // per_page, total=total, **filtros)


def registrar_auditoria(cursor, accion, tabla, registro, descripcion):
    cursor.callproc("SP_REGISTRAR_AUDITORIA", (session["persona_id"], accion, tabla, registro, descripcion))


@app.route("/solicitudes/nueva", methods=["GET", "POST"])
@login_required
def solicitud_nueva():
    if not session["puede_solicitar"] or session["rol"] == "Bodeguero":
        abort(403)
    ahora = datetime.now()
    persona_id = session["persona_id"]
    datos = {"fk_periodo": request.form.get("fk_periodo", type=int),
             "observaciones": request.form.get("observaciones", "").strip()}
    conexion = mysql.connection
    errores = {}
    with conexion.cursor() as cursor:
        cursor.execute("SELECT * FROM administracion_periodos WHERE ACTIVO = TRUE ORDER BY FECHA_INICIO DESC")
        periodos = cursor.fetchall()
        if request.method == "POST":
            errores = campos_faltantes("fk_periodo", "observaciones")
            if datos["fk_periodo"] not in {periodo["ID_PERIODO"] for periodo in periodos}:
                errores.setdefault("fk_periodo", "Seleccione un período activo")
            if not errores:
                bloqueo = False
                try:
                    cursor.execute("SELECT GET_LOCK(CONCAT('solicitudes:', MD5(DATABASE())), 5) AS adquirido")
                    bloqueo = cursor.fetchone()["adquirido"] == 1
                    if not bloqueo:
                        raise ValueError("No se pudo reservar el número de solicitud. Intente nuevamente.")
                    prefijo = f"SOL-{ahora.year}-"
                    cursor.execute(
                        """SELECT NUMERO_SOLICITUD FROM solicitudes
                           WHERE NUMERO_SOLICITUD REGEXP %s
                           ORDER BY CAST(SUBSTRING_INDEX(NUMERO_SOLICITUD, '-', -1) AS UNSIGNED) DESC
                           LIMIT 1 FOR UPDATE""", (f"^{prefijo}[0-9]+$",),
                    )
                    ultima = cursor.fetchone()
                    consecutivo = int(ultima["NUMERO_SOLICITUD"].rsplit("-", 1)[1]) + 1 if ultima else 1
                    numero = f"{prefijo}{consecutivo:03d}"
                    cursor.execute(
                        """INSERT INTO solicitudes (NUMERO_SOLICITUD, FECHA_SOLICITUD, HORA_SOLICITUD,
                               FK_ID_USUARIO_SOLICITANTE, FK_ID_USUARIO_DESTINATARIO, FK_ID_PERIODO,
                               AREA_RESPONSABILIDAD, OBSERVACIONES, ESTADO)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'BORRADOR')""",
                        (numero, ahora.date(), ahora.time().replace(microsecond=0), persona_id, persona_id,
                         datos["fk_periodo"], session["area"], datos["observaciones"]),
                    )
                    solicitud_id = cursor.lastrowid
                    registrar_auditoria(cursor, "CREAR_SOLICITUD", "solicitudes", solicitud_id,
                                        f"Solicitud creada: {numero}")
                    conexion.commit()
                    flash(f"Solicitud {numero} creada. Agregue materiales antes de enviarla.", "success")
                    return redirect(url_for("solicitud_detalle", id=solicitud_id))
                except ValueError as error:
                    conexion.rollback()
                    flash(str(error), "danger")
                except DatabaseError:
                    conexion.rollback()
                    app.logger.exception("Error al crear la solicitud")
                    flash("No se pudo crear la solicitud", "danger")
                finally:
                    if bloqueo:
                        cursor.execute("SELECT RELEASE_LOCK(CONCAT('solicitudes:', MD5(DATABASE())))")

    return render_template("solicitud_form.html", solicitud=datos, periodos=periodos,
                           action="crear", now=ahora, area_usuario=session["area"], errores=errores)


def cargar_solicitud(cursor, solicitud_id):
    cursor.execute(
        """SELECT s.*, v.SOLICITANTE, v.CARGO_SOLICITANTE, v.AREA_SOLICITANTE,
                  v.ROL_SOLICITANTE, v.DESTINATARIO, v.CARGO_DESTINATARIO, v.AREA_DESTINATARIO,
                  v.ROL_DESTINATARIO, v.PERIODO,
                  CONCAT(ap.NOMBRES, ' ', ap.APELLIDOS) AS NOMBRE_APROBADO,
                  CONCAT(en.NOMBRES, ' ', en.APELLIDOS) AS NOMBRE_ENTREGA
           FROM solicitudes s
           JOIN v_solicitudes_completas v ON v.ID_SOLICITUD = s.ID_SOLICITUD
           LEFT JOIN personas ap ON ap.ID_PERSONA = s.FK_ID_USUARIO_APROBADO
           LEFT JOIN personas en ON en.ID_PERSONA = s.FK_ID_USUARIO_ENTREGA
           WHERE s.ID_SOLICITUD = %s""", (solicitud_id,),
    )
    solicitud = cursor.fetchone()
    if not solicitud:
        abort(404)
    persona_id = session["persona_id"]
    rol = session["rol"]
    if rol == "Bodeguero":
        permitido = solicitud["FK_ID_USUARIO_DESTINATARIO"] == persona_id and solicitud["ESTADO"] in ("APROBADA", "ENTREGADA")
    else:
        permitido = solicitud["FK_ID_USUARIO_SOLICITANTE"] == persona_id or (
            rol == "Director" and solicitud["ESTADO"] != "BORRADOR"
        )
    if not permitido:
        abort(403)
    return solicitud


def cargar_detalles(cursor, solicitud_id):
    cursor.execute(
        """SELECT d.*, m.CODIGO, m.DESCRIPCION AS MATERIAL, m.PRECIO_UNITARIO,
                  d.CANTIDAD * m.PRECIO_UNITARIO AS SUBTOTAL
           FROM detalle_solicitud d JOIN materiales m ON m.ID_MATERIAL = d.FK_ID_MATERIAL
           WHERE d.FK_ID_SOLICITUD = %s ORDER BY d.ID_DETALLE""", (solicitud_id,),
    )
    return cursor.fetchall()


@app.get("/solicitudes/detalle/<int:id>")
@login_required
def solicitud_detalle(id):
    return mostrar_solicitud(id)


def mostrar_solicitud(id, errores=None):
    with mysql.connection.cursor() as cursor:
        solicitud = cargar_solicitud(cursor, id)
        persona_id = session["persona_id"]
        es_solicitante = solicitud["FK_ID_USUARIO_SOLICITANTE"] == persona_id
        es_destinatario = solicitud["FK_ID_USUARIO_DESTINATARIO"] == persona_id
        estado = solicitud["ESTADO"]
        if estado == "RECHAZADA" and es_solicitante and not solicitud["RECHAZO_VISTO"]:
            cursor.execute("UPDATE solicitudes SET RECHAZO_VISTO = TRUE WHERE ID_SOLICITUD = %s AND ESTADO = 'RECHAZADA'",
                           (id,))
            mysql.connection.commit()
        detalles = cargar_detalles(cursor, id)
        materiales = ()
        puede_editar = (es_solicitante and session["puede_solicitar"] and session["rol"] != "Bodeguero"
                        and estado in ("BORRADOR", "PENDIENTE"))
        if errores and not puede_editar:
            abort(403)
        if puede_editar:
            cursor.execute("""SELECT ID_MATERIAL, CODIGO, DESCRIPCION, UNIDAD_MEDIDA, STOCK_ACTUAL, PRECIO_UNITARIO
                              FROM materiales WHERE ACTIVO = TRUE ORDER BY DESCRIPCION""")
            materiales = cursor.fetchall()

    return render_template(
        "solicitud_detalle.html", solicitud=solicitud, detalles=detalles,
        total=sum(d["SUBTOTAL"] or 0 for d in detalles), materiales=materiales,
        es_solicitante=es_solicitante, puede_editar=puede_editar,
        errores=errores or {},
        puede_aprobar=es_destinatario and not es_solicitante and estado == "PENDIENTE" and session["rol"] == "Director",
        puede_entregar=es_destinatario and estado == "APROBADA" and session["rol"] == "Bodeguero",
    )


def bloquear_solicitud(cursor, solicitud_id):
    cursor.execute(
        """SELECT ESTADO, FK_ID_USUARIO_SOLICITANTE, FK_ID_USUARIO_DESTINATARIO
           FROM solicitudes WHERE ID_SOLICITUD = %s FOR UPDATE""", (solicitud_id,),
    )
    solicitud = cursor.fetchone()
    if not solicitud:
        abort(404)
    return solicitud


def comprobar_solicitante(solicitud, estados):
    if (solicitud["FK_ID_USUARIO_SOLICITANTE"] != session["persona_id"] or not session["puede_solicitar"]
            or session["rol"] == "Bodeguero"):
        abort(403)
    if solicitud["ESTADO"] not in estados:
        raise ValueError("El estado de la solicitud ya no permite esta operación")


def ejecutar_operacion(operacion, mensaje):
    conexion = mysql.connection
    try:
        with conexion.cursor() as cursor:
            operacion(cursor)
        conexion.commit()
        flash(mensaje, "success")
        return True
    except ValueError as error:
        conexion.rollback()
        flash(str(error), "warning")
    except DatabaseError:
        conexion.rollback()
        app.logger.exception("Error al guardar la operación")
        flash("No se pudo guardar la operación. Intente nuevamente.", "danger")
    return False


@app.post("/solicitudes/agregar-material/<int:id>")
@login_required
def solicitud_agregar_material(id):
    errores = campos_faltantes("fk_material", "cantidad", "observacion_item")
    if errores:
        return mostrar_solicitud(id, errores)

    def agregar(cursor):
        comprobar_solicitante(bloquear_solicitud(cursor, id), ("BORRADOR", "PENDIENTE"))
        material_id = request.form.get("fk_material", type=int)
        cantidad = request.form.get("cantidad", type=int)
        observacion = request.form.get("observacion_item", "").strip()
        if not material_id or cantidad is None or not 0 < cantidad <= 2147483647 or not 1 <= len(observacion) <= 200:
            raise ValueError("Ingrese un material, una cantidad válida y una observación de hasta 200 caracteres")
        cursor.execute(
            """SELECT STOCK_ACTUAL, UNIDAD_MEDIDA FROM materiales WHERE ID_MATERIAL = %s AND ACTIVO = TRUE FOR SHARE""",
            (material_id,),
        )
        material = cursor.fetchone()
        if not material:
            raise ValueError("Seleccione un material activo")
        cursor.execute("""SELECT CANTIDAD FROM detalle_solicitud
                          WHERE FK_ID_SOLICITUD = %s AND FK_ID_MATERIAL = %s FOR SHARE""", (id, material_id))
        acumulado = sum(detalle["CANTIDAD"] for detalle in cursor.fetchall())
        disponible = material["STOCK_ACTUAL"] or 0
        if acumulado + cantidad > disponible:
            raise ValueError(f"Stock insuficiente. Disponible: {disponible}, ya solicitado: {acumulado}")
        cursor.execute(
            """INSERT INTO detalle_solicitud (FK_ID_SOLICITUD, FK_ID_MATERIAL, CANTIDAD, UNIDAD_MEDIDA, OBSERVACION_ITEM)
               VALUES (%s, %s, %s, %s, %s)""", (id, material_id, cantidad, material["UNIDAD_MEDIDA"], observacion),
        )
        registrar_auditoria(cursor, "AGREGAR_MATERIAL", "detalle_solicitud", cursor.lastrowid,
                            f"Material {material_id} agregado a solicitud {id}")

    ejecutar_operacion(agregar, "Material agregado")
    return redirect(url_for("solicitud_detalle", id=id))


@app.post("/solicitudes/eliminar-material/<int:id_detalle>")
@login_required
def solicitud_eliminar_material(id_detalle):
    with mysql.connection.cursor() as cursor:
        cursor.execute("SELECT FK_ID_SOLICITUD FROM detalle_solicitud WHERE ID_DETALLE = %s", (id_detalle,))
        detalle = cursor.fetchone()
    if not detalle:
        abort(404)
    solicitud_id = detalle["FK_ID_SOLICITUD"]

    def eliminar(cursor):
        comprobar_solicitante(bloquear_solicitud(cursor, solicitud_id), ("BORRADOR", "PENDIENTE"))
        cursor.execute("DELETE FROM detalle_solicitud WHERE ID_DETALLE = %s AND FK_ID_SOLICITUD = %s",
                       (id_detalle, solicitud_id))
        if not cursor.rowcount:
            raise ValueError("El detalle ya no existe")
        registrar_auditoria(cursor, "ELIMINAR_MATERIAL", "detalle_solicitud", id_detalle, "Material eliminado de solicitud")

    ejecutar_operacion(eliminar, "Material eliminado de la solicitud")
    return redirect(url_for("solicitud_detalle", id=solicitud_id))


def buscar_responsable(cursor, rol):
    cursor.execute(
        """SELECT p.ID_PERSONA FROM personas p JOIN roles r ON r.ID_ROL = p.FK_ID_ROL
           WHERE r.NOMBRE_ROL = %s AND r.ACTIVO = TRUE AND p.ACTIVO = TRUE
           ORDER BY p.ID_PERSONA LIMIT 1 FOR SHARE""", (rol,),
    )
    persona = cursor.fetchone()
    if not persona:
        raise ValueError(f"No hay una cuenta activa para el rol {rol}")
    return persona["ID_PERSONA"]


def comprobar_materiales(cursor, id):
    cursor.execute("SELECT 1 FROM detalle_solicitud WHERE FK_ID_SOLICITUD = %s LIMIT 1 FOR SHARE", (id,))
    if not cursor.fetchone():
        raise ValueError("La solicitud debe tener al menos un material")


def marcar_aprobada(cursor, id, bodeguero):
    cursor.execute(
        """UPDATE solicitudes SET ESTADO = 'APROBADA', FK_ID_USUARIO_APROBADO = %s,
                  FECHA_APROBACION = NOW(), FK_ID_USUARIO_DESTINATARIO = %s WHERE ID_SOLICITUD = %s""",
        (session["persona_id"], bodeguero, id),
    )


@app.post("/solicitudes/enviar-aprobacion/<int:id>")
@login_required
def solicitud_enviar_aprobacion(id):
    def enviar(cursor):
        comprobar_solicitante(bloquear_solicitud(cursor, id), ("BORRADOR",))
        comprobar_materiales(cursor, id)
        if session["rol"] == "Director":
            marcar_aprobada(cursor, id, buscar_responsable(cursor, "Bodeguero"))
        else:
            cursor.execute("""UPDATE solicitudes SET ESTADO = 'PENDIENTE', FK_ID_USUARIO_DESTINATARIO = %s
                              WHERE ID_SOLICITUD = %s""", (buscar_responsable(cursor, "Director"), id))
        registrar_auditoria(cursor, "ENVIAR_APROBACION", "solicitudes", id, "Solicitud enviada")

    ejecutar_operacion(enviar, "Solicitud enviada")
    return redirect(url_for("solicitud_detalle", id=id))


def resolver_solicitud(id, aprobar):
    def resolver(cursor):
        solicitud = bloquear_solicitud(cursor, id)
        if solicitud["ESTADO"] != "PENDIENTE":
            raise ValueError("La solicitud ya no está pendiente de aprobación")
        if solicitud["FK_ID_USUARIO_DESTINATARIO"] != session["persona_id"] or solicitud["FK_ID_USUARIO_SOLICITANTE"] == session["persona_id"]:
            abort(403)
        if aprobar:
            comprobar_materiales(cursor, id)
            marcar_aprobada(cursor, id, buscar_responsable(cursor, "Bodeguero"))
            registrar_auditoria(cursor, "APROBAR_SOLICITUD", "solicitudes", id, "Solicitud aprobada")
        else:
            cursor.execute("UPDATE solicitudes SET ESTADO = 'RECHAZADA', RECHAZO_VISTO = FALSE WHERE ID_SOLICITUD = %s", (id,))
            registrar_auditoria(cursor, "RECHAZAR_SOLICITUD", "solicitudes", id, "Solicitud rechazada")

    ejecutar_operacion(resolver, "Solicitud aprobada y enviada a bodega" if aprobar else "Solicitud rechazada")
    return redirect(url_for("solicitud_detalle", id=id))


@app.post("/solicitudes/aprobar/<int:id>")
@requiere_rol("Director")
def solicitud_aprobar(id):
    return resolver_solicitud(id, aprobar=True)


@app.post("/solicitudes/rechazar/<int:id>")
@requiere_rol("Director")
def solicitud_rechazar(id):
    return resolver_solicitud(id, aprobar=False)


def registrar_movimiento(cursor, material_id, tipo, delta, observacion, detalle_id=None):
    cursor.execute("SELECT DESCRIPCION, STOCK_ACTUAL, ACTIVO FROM materiales WHERE ID_MATERIAL = %s FOR UPDATE",
                   (material_id,))
    material = cursor.fetchone()
    if not material or not material["ACTIVO"]:
        raise ValueError("El material seleccionado ya no está activo")
    anterior = material["STOCK_ACTUAL"] or 0
    actual = anterior + delta
    if delta < 0 and actual < 0:
        raise ValueError(f'Stock insuficiente para {material["DESCRIPCION"]}. Disponible: {anterior}')
    if actual > 2147483647 or abs(delta) > 2147483647:
        raise ValueError("La cantidad excede el máximo permitido para el stock")
    cursor.execute("UPDATE materiales SET STOCK_ACTUAL = %s WHERE ID_MATERIAL = %s", (actual, material_id))
    cursor.execute(
        """INSERT INTO kardex (FK_ID_MATERIAL, TIPO_MOVIMIENTO, CANTIDAD, STOCK_ANTERIOR, STOCK_ACTUAL,
                               FK_ID_USUARIO_RESPONSABLE, FK_ID_DETALLE_SOLICITUD, OBSERVACION)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
        (material_id, tipo, abs(delta), anterior, actual, session["persona_id"], detalle_id, observacion),
    )
    return cursor.lastrowid


@app.post("/solicitudes/entregar/<int:id>")
@requiere_rol("Bodeguero")
def solicitud_entregar(id):
    def entregar(cursor):
        solicitud = bloquear_solicitud(cursor, id)
        if solicitud["FK_ID_USUARIO_DESTINATARIO"] != session["persona_id"]:
            abort(403)
        if solicitud["ESTADO"] != "APROBADA":
            raise ValueError("Solo se puede entregar una solicitud aprobada")
        cursor.execute("""SELECT ID_DETALLE, FK_ID_MATERIAL, CANTIDAD, CANTIDAD_ENTREGADA FROM detalle_solicitud
                          WHERE FK_ID_SOLICITUD = %s ORDER BY FK_ID_MATERIAL, ID_DETALLE FOR UPDATE""", (id,))
        detalles = cursor.fetchall()
        if not detalles:
            raise ValueError("La solicitud no tiene materiales")
        for detalle in detalles:
            saldo = detalle["CANTIDAD"] - (detalle["CANTIDAD_ENTREGADA"] or 0)
            if saldo < 0 or detalle["CANTIDAD"] <= 0:
                raise ValueError("La cantidad de un detalle es inválida")
            if saldo:
                registrar_movimiento(cursor, detalle["FK_ID_MATERIAL"], "SALIDA", -saldo,
                                     f"Entrega solicitud {id}", detalle["ID_DETALLE"])
        cursor.execute("""UPDATE detalle_solicitud SET ESTADO_ENTREGA = 'COMPLETA', CANTIDAD_ENTREGADA = CANTIDAD
                          WHERE FK_ID_SOLICITUD = %s""", (id,))
        cursor.execute("""UPDATE solicitudes SET ESTADO = 'ENTREGADA', FK_ID_USUARIO_ENTREGA = %s,
                              FECHA_ENTREGA = NOW() WHERE ID_SOLICITUD = %s""", (session["persona_id"], id))
        registrar_auditoria(cursor, "ENTREGAR_SOLICITUD", "solicitudes", id, "Solicitud entregada")

    ejecutar_operacion(entregar, "Solicitud entregada. Stock y Kardex actualizados.")
    return redirect(url_for("solicitud_detalle", id=id))


@app.get("/solicitudes/pdf/<int:id>")
@login_required
def solicitud_pdf(id):
    with mysql.connection.cursor() as cursor:
        solicitud = cargar_solicitud(cursor, id)
        detalles = cargar_detalles(cursor, id)
    return render_template("solicitud_pdf.html", solicitud=solicitud, detalles=detalles, now=datetime.now())


# ============================================================
# MÓDULO: KARDEX
# ============================================================


@app.get("/kardex")
@requiere_rol("Bodeguero")
def kardex():
    page = max(1, request.args.get("page", 1, type=int))
    per_page = 10
    with mysql.connection.cursor() as cursor:
        cursor.execute("SELECT COUNT(*) AS total FROM kardex")
        total = cursor.fetchone()["total"]
        cursor.execute(
            """SELECT k.*, m.DESCRIPCION AS MATERIAL, m.CODIGO, CONCAT(p.NOMBRES, ' ', p.APELLIDOS) AS RESPONSABLE
               FROM kardex k JOIN materiales m ON m.ID_MATERIAL = k.FK_ID_MATERIAL
               JOIN personas p ON p.ID_PERSONA = k.FK_ID_USUARIO_RESPONSABLE
               ORDER BY k.FECHA_MOVIMIENTO DESC, k.ID_KARDEX DESC LIMIT %s OFFSET %s""",
            (per_page, (page - 1) * per_page),
        )
        registros = cursor.fetchall()
    return render_template("kardex.html", kardex=registros, page=page, total=total,
                           total_pages=(total + per_page - 1) // per_page)


@app.route("/kardex/entrada", methods=["GET", "POST"])
@requiere_rol("Bodeguero")
def kardex_entrada():
    errores = {}
    conexion = mysql.connection
    with conexion.cursor() as cursor:
        if request.method == "POST":
            material_id = request.form.get("fk_material", type=int)
            cantidad = request.form.get("cantidad", type=int)
            observacion = request.form.get("observacion", "").strip()
            errores = campos_faltantes("fk_material", "cantidad", "observacion")
            if not material_id:
                errores.setdefault("fk_material", "Seleccione un material")
            if cantidad is None or not 0 < cantidad <= 2147483647:
                errores.setdefault("cantidad", "Ingrese una cantidad positiva válida")
            if not 1 <= len(observacion) <= 255:
                errores.setdefault("observacion", "Ingrese el motivo de la entrada en hasta 255 caracteres")
            if not errores:
                try:
                    movimiento = registrar_movimiento(cursor, material_id, "ENTRADA", cantidad, observacion)
                    registrar_auditoria(cursor, "ENTRADA_KARDEX", "kardex", movimiento, "Entrada de stock registrada")
                    conexion.commit()
                    flash("Entrada registrada. Stock actualizado.", "success")
                    return redirect(url_for("kardex"))
                except ValueError as error:
                    conexion.rollback()
                    errores["fk_material"] = str(error)
                except DatabaseError:
                    conexion.rollback()
                    app.logger.exception("Error al registrar la entrada")
                    flash("No se pudo registrar la entrada", "danger")
        cursor.execute("""SELECT ID_MATERIAL, CODIGO, DESCRIPCION, STOCK_ACTUAL FROM materiales
                          WHERE ACTIVO = TRUE ORDER BY DESCRIPCION""")
        materiales = cursor.fetchall()
    return render_template("kardex_entrada.html", materiales=materiales, errores=errores)


def contar_notificaciones(cursor, *, incluir_aprobadas=True):
    persona_id = session["persona_id"]
    rol = session["rol"]
    if rol in ("Director", "Bodeguero"):
        estado = "PENDIENTE" if rol == "Director" else "APROBADA"
        cursor.execute("""SELECT COUNT(*) AS pendientes, 0 AS rechazos FROM solicitudes
                          WHERE ESTADO = %s AND FK_ID_USUARIO_DESTINATARIO = %s""", (estado, persona_id))
    else:
        cursor.execute("""SELECT COUNT(CASE WHEN ESTADO = 'PENDIENTE' OR (%s AND ESTADO = 'APROBADA') THEN 1 END) AS pendientes,
                                 COUNT(CASE WHEN ESTADO = 'RECHAZADA' AND COALESCE(RECHAZO_VISTO, FALSE) = FALSE THEN 1 END) AS rechazos
                          FROM solicitudes WHERE FK_ID_USUARIO_SOLICITANTE = %s""", (incluir_aprobadas, persona_id))
    return cursor.fetchone()


@app.get("/api/notificaciones")
@login_required
def get_notificaciones():
    with mysql.connection.cursor() as cursor:
        conteo = contar_notificaciones(cursor)
        critico = 0
        if session["rol"] == "Bodeguero":
            cursor.execute("SELECT COUNT(*) AS total FROM materiales WHERE ACTIVO = TRUE AND STOCK_ACTUAL <= STOCK_MINIMO")
            critico = cursor.fetchone()["total"]
    return jsonify(solicitudes_pendientes=conteo["pendientes"], stock_critico=critico,
                   rechazos_no_vistos=conteo["rechazos"], rol=session["rol"])


# ============================================================
# ✅ RUTA: Exportar Solicitudes a EXCEL (Corregida)
# ==========================================================
@app.route("/solicitudes/exportar/excel")
@login_required
def exportar_solicitudes_excel():
    filtros = filtros_solicitudes()
    try:
        with mysql.connection.cursor() as cursor:
            resultados, _ = consultar_solicitudes(cursor, filtros)

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Reporte de Solicitudes"

        # Estilos para el encabezado
        header_fill = PatternFill(
            start_color="1a3a6b", end_color="1a3a6b", fill_type="solid"
        )
        header_font = Font(color="FFFFFF", bold=True)

        headers = [
            "N° Solicitud",
            "Fecha",
            "Hora",
            "Solicitante",
            "Destinatario",
            "Estado",
            "Período",
        ]
        ws.append(headers)

        for col in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=col)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center")

        for row in resultados:
            numero_solicitud = (
                str(row["NUMERO_SOLICITUD"]) if row["NUMERO_SOLICITUD"] else ""
            )
            fecha = row["FECHA_SOLICITUD"].strftime("%d/%m/%Y")
            hora = str(row["HORA_SOLICITUD"]) if row["HORA_SOLICITUD"] else "-"
            solicitante = str(row["SOLICITANTE"]) if row["SOLICITANTE"] else ""
            destinatario = str(row["DESTINATARIO"]) if row["DESTINATARIO"] else ""
            estado = str(row["ESTADO"]) if row["ESTADO"] else ""
            periodo = str(row["PERIODO"]) if row["PERIODO"] else ""

            ws.append(
                [
                    numero_solicitud,
                    fecha,
                    hora,
                    solicitante,
                    destinatario,
                    estado,
                    periodo,
                ]
            )

            for cell in ws[ws.max_row]:
                if cell.data_type == "f":
                    cell.data_type = "s"

        for column in ws.columns:
            max_length = max(len(str(cell.value or "")) for cell in column)
            ws.column_dimensions[column[0].column_letter].width = min(max_length + 2, 65)

        # Guardar en memoria y enviar al navegador
        output = io.BytesIO()
        wb.save(output)
        output.seek(0)

        fecha_archivo = datetime.now().strftime("%Y%m%d_%H%M%S")

        return send_file(
            output,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            as_attachment=True,
            download_name=f"Reporte_Solicitudes_{fecha_archivo}.xlsx",
        )

    except (DatabaseError, OSError, ValueError):
        app.logger.exception("Error al generar el reporte Excel")
        flash("No se pudo generar el reporte Excel", "danger")
        return redirect(url_for("solicitudes"))


# ==========================================================
# ✅ RUTA: Exportar Solicitudes a PDF (Corregida)
# ==========================================================
@app.route("/solicitudes/exportar/pdf")
@login_required
def exportar_solicitudes_pdf():
    filtros = filtros_solicitudes()
    with mysql.connection.cursor() as cursor:
        resultados, _ = consultar_solicitudes(cursor, filtros)
    for resultado in resultados:
        resultado["FECHA"] = resultado["FECHA_SOLICITUD"].strftime("%d/%m/%Y")
    return render_template("reporte_lista_pdf.html", resultados=resultados, filtros=filtros, now=datetime.now())


if __name__ == "__main__":
    app.run()
