-- GAD Municipal de San Miguel de Urcuquí
-- Seleccionar gad_urcuqui_solicitudes o una copia restaurada en MySQL.
-- Ejecutar una vez, con la aplicación detenida.
-- Para una instalación nueva, importar primero BACKUP SISTEMA SUMINISTROS.sql.
-- Tomar un respaldo antes de aplicar a una base existente y detenerse en el primer error.
-- MySQL confirma cada cambio de estructura por separado.

SET NAMES utf8mb4 COLLATE utf8mb4_unicode_ci;

-- MySQL actualiza las referencias de InnoDB al renombrar la tabla y su clave.
-- Se conservan los nombres FK_ID_USUARIO* que consulta la versión actual de Flask.
ALTER TABLE usuarios
    RENAME COLUMN ID_USUARIO TO ID_PERSONA,
    ALGORITHM=INPLACE;

ALTER TABLE usuarios
    ADD COLUMN FECHA_NACIMIENTO DATE DEFAULT NULL AFTER EMAIL,
    ADD COLUMN PASSWORD_HASH VARCHAR(255) CHARACTER SET ascii COLLATE ascii_bin
        DEFAULT NULL COMMENT 'Hash bcrypt generado por la aplicación' AFTER FECHA_NACIMIENTO,
    ADD INDEX IDX_PERSONAS_ROL_ACTIVO (FK_ID_ROL, ACTIVO),
    DROP INDEX FK_ID_ROL,
    ADD CONSTRAINT CK_PERSONAS_PASSWORD_HASH CHECK (
        PASSWORD_HASH IS NULL OR REGEXP_LIKE(
            PASSWORD_HASH, '^[$]2[aby][$](0[4-9]|[12][0-9]|3[01])[$][./A-Za-z0-9]{53}$', 'c'
        )
    );

RENAME TABLE usuarios TO personas;

-- Vista actualizable para las consultas antiguas. No expone la fecha de nacimiento ni el hash.
CREATE VIEW usuarios AS
SELECT ID_PERSONA AS ID_USUARIO, NOMBRES, APELLIDOS, CARGO, EMAIL, TELEFONO,
       CELULAR, FK_ID_ROL, FK_ID_AREA, ACTIVO, FECHA_REGISTRO, FECHA_ULTIMO_ACCESO
FROM personas;

CREATE VIEW v_personas_completas AS
SELECT p.ID_PERSONA, CONCAT(p.NOMBRES, ' ', p.APELLIDOS) AS NOMBRE_COMPLETO,
       p.NOMBRES, p.APELLIDOS, p.CARGO, p.EMAIL, p.FECHA_NACIMIENTO,
       p.TELEFONO, p.CELULAR, p.FK_ID_ROL, p.FK_ID_AREA, r.NOMBRE_ROL,
       r.NIVEL_JERARQUICO, r.PUEDE_SOLICITAR, a.NOMBRE_AREA, p.ACTIVO,
       p.FECHA_REGISTRO, p.FECHA_ULTIMO_ACCESO
FROM personas p
JOIN roles r ON r.ID_ROL = p.FK_ID_ROL
JOIN areas a ON a.ID_AREA = p.FK_ID_AREA;

CREATE OR REPLACE VIEW v_usuarios_completos AS
SELECT ID_PERSONA AS ID_USUARIO, NOMBRE_COMPLETO, NOMBRES, APELLIDOS, CARGO,
       EMAIL, TELEFONO, CELULAR, NOMBRE_ROL, NIVEL_JERARQUICO,
       NOMBRE_AREA AS AREA, ACTIVO
FROM v_personas_completas;

CREATE OR REPLACE VIEW v_solicitudes_completas AS
SELECT s.ID_SOLICITUD, s.NUMERO_SOLICITUD, s.FECHA_SOLICITUD,
       ps.NOMBRE_COMPLETO AS SOLICITANTE, ps.CARGO AS CARGO_SOLICITANTE,
       ps.NOMBRE_AREA AS AREA_SOLICITANTE, ps.NOMBRE_ROL AS ROL_SOLICITANTE,
       pd.NOMBRE_COMPLETO AS DESTINATARIO, pd.CARGO AS CARGO_DESTINATARIO,
       pd.NOMBRE_AREA AS AREA_DESTINATARIO, pd.NOMBRE_ROL AS ROL_DESTINATARIO,
       ap.NOMBRE_PERIODO AS PERIODO, s.AREA_RESPONSABILIDAD, s.ESTADO, s.OBSERVACIONES
FROM solicitudes s
JOIN v_personas_completas ps ON ps.ID_PERSONA = s.FK_ID_USUARIO_SOLICITANTE
JOIN v_personas_completas pd ON pd.ID_PERSONA = s.FK_ID_USUARIO_DESTINATARIO
JOIN administracion_periodos ap ON ap.ID_PERIODO = s.FK_ID_PERIODO;

-- La aplicación debe confirmar o revertir en una transacción los procedimientos
-- que escriben la persona y el registro de auditoría.
DROP PROCEDURE IF EXISTS SP_CREAR_USUARIO;

DELIMITER $$

-- El formulario actual aún registra personas sin credencial.
CREATE PROCEDURE SP_CREAR_USUARIO(
    IN p_nombres VARCHAR(100),
    IN p_apellidos VARCHAR(100),
    IN p_cargo VARCHAR(100),
    IN p_email VARCHAR(100),
    IN p_telefono VARCHAR(20),
    IN p_celular VARCHAR(20),
    IN p_fk_id_rol INT,
    IN p_fk_id_area INT,
    IN p_usuario_id INT
)
BEGIN
    DECLARE v_id_persona INT;
    DECLARE EXIT HANDLER FOR 1062
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'El correo electrónico ya está registrado';

    INSERT INTO personas (NOMBRES, APELLIDOS, CARGO, EMAIL, TELEFONO, CELULAR, FK_ID_ROL, FK_ID_AREA)
    VALUES (p_nombres, p_apellidos, p_cargo, p_email, p_telefono, p_celular, p_fk_id_rol, p_fk_id_area);

    SET v_id_persona = LAST_INSERT_ID();
    CALL SP_REGISTRAR_AUDITORIA(p_usuario_id, 'CREAR_USUARIO', 'usuarios',
                              v_id_persona, CONCAT('Usuario creado: ', p_nombres, ' ', p_apellidos));
    SELECT v_id_persona AS ID_USUARIO;
END$$

CREATE PROCEDURE SP_CREAR_PERSONA(
    IN p_nombres VARCHAR(100),
    IN p_apellidos VARCHAR(100),
    IN p_cargo VARCHAR(100),
    IN p_email VARCHAR(100),
    IN p_fecha_nacimiento DATE,
    IN p_password_hash VARCHAR(255),
    IN p_telefono VARCHAR(20),
    IN p_celular VARCHAR(20),
    IN p_id_rol INT,
    IN p_id_area INT,
    IN p_id_responsable INT
)
BEGIN
    DECLARE v_id_persona INT;
    DECLARE EXIT HANDLER FOR 1062
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'El correo electrónico ya está registrado';

    IF p_fecha_nacimiento > CURRENT_DATE() THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'La fecha de nacimiento no puede ser futura';
    END IF;
    IF p_password_hash IS NULL THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Se requiere el hash de la contraseña';
    END IF;

    INSERT INTO personas (
        NOMBRES, APELLIDOS, CARGO, EMAIL, FECHA_NACIMIENTO, PASSWORD_HASH,
        TELEFONO, CELULAR, FK_ID_ROL, FK_ID_AREA
    ) VALUES (
        p_nombres, p_apellidos, p_cargo, TRIM(p_email), p_fecha_nacimiento,
        p_password_hash, p_telefono, p_celular, p_id_rol, p_id_area
    );

    SET v_id_persona = LAST_INSERT_ID();
    CALL SP_REGISTRAR_AUDITORIA(p_id_responsable, 'CREAR_PERSONA', 'personas',
                              v_id_persona, 'Persona registrada');
    SELECT v_id_persona AS ID_PERSONA;
END$$

CREATE PROCEDURE SP_EDITAR_PERSONA(
    IN p_id_persona INT,
    IN p_nombres VARCHAR(100),
    IN p_apellidos VARCHAR(100),
    IN p_cargo VARCHAR(100),
    IN p_email VARCHAR(100),
    IN p_fecha_nacimiento DATE,
    IN p_telefono VARCHAR(20),
    IN p_celular VARCHAR(20),
    IN p_id_rol INT,
    IN p_id_area INT,
    IN p_activo BOOLEAN,
    IN p_id_responsable INT
)
BEGIN
    DECLARE v_id_persona INT DEFAULT NULL;
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_id_persona = NULL;
    DECLARE EXIT HANDLER FOR 1062
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'El correo electrónico ya está registrado';

    IF p_fecha_nacimiento > CURRENT_DATE() THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'La fecha de nacimiento no puede ser futura';
    END IF;
    IF p_activo IS NULL OR p_activo NOT IN (0, 1) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'El estado activo debe ser 0 o 1';
    END IF;

    SELECT ID_PERSONA INTO v_id_persona FROM personas
    WHERE ID_PERSONA = p_id_persona FOR UPDATE;
    IF v_id_persona IS NULL THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'La persona no existe';
    END IF;

    UPDATE personas
    SET NOMBRES = p_nombres, APELLIDOS = p_apellidos, CARGO = p_cargo,
        EMAIL = TRIM(p_email), FECHA_NACIMIENTO = p_fecha_nacimiento,
        TELEFONO = p_telefono, CELULAR = p_celular, FK_ID_ROL = p_id_rol,
        FK_ID_AREA = p_id_area, ACTIVO = p_activo
    WHERE ID_PERSONA = p_id_persona;

    CALL SP_REGISTRAR_AUDITORIA(p_id_responsable, 'EDITAR_PERSONA', 'personas',
                              p_id_persona, 'Datos de la persona actualizados');
END$$

CREATE PROCEDURE SP_OBTENER_PERSONA(IN p_id_persona INT)
BEGIN
    SELECT * FROM v_personas_completas WHERE ID_PERSONA = p_id_persona;
END$$

CREATE PROCEDURE SP_LISTAR_PERSONAS()
BEGIN
    SELECT * FROM v_personas_completas ORDER BY APELLIDOS, NOMBRES, ID_PERSONA;
END$$

CREATE PROCEDURE SP_CAMBIAR_PASSWORD_PERSONA(
    IN p_id_persona INT,
    IN p_password_hash VARCHAR(255),
    IN p_id_responsable INT
)
BEGIN
    DECLARE v_id_persona INT DEFAULT NULL;
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET v_id_persona = NULL;

    IF p_password_hash IS NULL THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Se requiere el hash de la contraseña';
    END IF;

    SELECT ID_PERSONA INTO v_id_persona FROM personas
    WHERE ID_PERSONA = p_id_persona FOR UPDATE;
    IF v_id_persona IS NULL THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'La persona no existe';
    END IF;

    UPDATE personas SET PASSWORD_HASH = p_password_hash WHERE ID_PERSONA = p_id_persona;
    CALL SP_REGISTRAR_AUDITORIA(p_id_responsable, 'CAMBIAR_PASSWORD', 'personas',
                              p_id_persona, 'Credencial de la persona actualizada');
END$$

-- Conceder EXECUTE solo al servidor de la aplicación, que verifica la contraseña con bcrypt.
CREATE PROCEDURE SP_OBTENER_CREDENCIAL_PERSONA(IN p_email VARCHAR(100))
BEGIN
    SELECT p.ID_PERSONA, p.PASSWORD_HASH
    FROM personas p
    JOIN roles r ON r.ID_ROL = p.FK_ID_ROL
    WHERE p.EMAIL = TRIM(p_email) AND p.ACTIVO = TRUE AND r.ACTIVO = TRUE
      AND p.PASSWORD_HASH IS NOT NULL;
END$$

DELIMITER ;
