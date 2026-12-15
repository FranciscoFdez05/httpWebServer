"""Cifrado en disco de los archivos privados.

Dos niveles: el formato de cifrado.py por sí solo (ida y vuelta, rangos,
manipulación, truncado, clave equivocada) y su uso desde la aplicación (qué
queda en disco al subir, al cambiar permisos y al sincronizar desde Admin).
"""

import os
import sqlite3

import pytest

import cifrado
from conftest import crear_usuario, entrar, subir

CLAVE = bytes(range(32))
OTRA_CLAVE = bytes(32)
BLOQUE = cifrado.TAMANO_BLOQUE


def _contenido(tamano):
    # No repetitivo, para que un error de desplazamiento entre bloques no
    # pase desapercibido por casualidad.
    return bytes((i * 31 + i // 251) % 256 for i in range(tamano))


def _cifrar(tmp_path, datos, clave=CLAVE):
    claro = tmp_path / "claro"
    claro.write_bytes(datos)
    cifradoRuta = tmp_path / "cifrado"
    cifrado.cifrarArchivo(str(claro), str(cifradoRuta), clave)
    return cifradoRuta


# ── Formato ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("tamano", [0, 1, BLOQUE - 1, BLOQUE, BLOQUE + 1, 2 * BLOQUE, 2 * BLOQUE + 7])
def test_ida_y_vuelta_en_los_limites_de_bloque(tmp_path, tamano):
    datos = _contenido(tamano)
    ruta = _cifrar(tmp_path, datos)

    assert cifrado.tamanoDescifrado(os.path.getsize(ruta)) == tamano
    with cifrado.LectorDescifrado(str(ruta), CLAVE) as lector:
        assert lector.tamano == tamano
        assert lector.read() == datos


def test_el_contenido_no_queda_en_claro(tmp_path):
    datos = b"texto-secreto-reconocible " * 100
    ruta = _cifrar(tmp_path, datos)
    assert b"texto-secreto-reconocible" not in ruta.read_bytes()


def test_dos_cifrados_del_mismo_archivo_son_distintos(tmp_path):
    datos = _contenido(1000)
    primero = _cifrar(tmp_path, datos).read_bytes()
    segundo = _cifrar(tmp_path, datos).read_bytes()
    assert primero != segundo


def test_lectura_con_seek_cruzando_bloques(tmp_path):
    datos = _contenido(3 * BLOQUE + 123)
    ruta = _cifrar(tmp_path, datos)
    with cifrado.LectorDescifrado(str(ruta), CLAVE) as lector:
        for inicio, longitud in [(0, 10), (BLOQUE - 5, 10), (2 * BLOQUE + 1, BLOQUE + 50),
                                 (len(datos) - 3, 100), (len(datos), 10)]:
            lector.seek(inicio)
            assert lector.read(longitud) == datos[inicio:inicio + longitud]
        lector.seek(-4, os.SEEK_END)
        assert lector.read() == datos[-4:]


def test_clave_maestra_equivocada(tmp_path):
    ruta = _cifrar(tmp_path, b"hola")
    assert not cifrado.esCifradoValido(str(ruta), OTRA_CLAVE)
    assert cifrado.tieneCabecera(str(ruta))
    with pytest.raises(cifrado.ArchivoCorrupto):
        cifrado.LectorDescifrado(str(ruta), OTRA_CLAVE)


def test_un_bit_cambiado_se_detecta(tmp_path):
    ruta = _cifrar(tmp_path, _contenido(5000))
    crudo = bytearray(ruta.read_bytes())
    crudo[cifrado.TAMANO_CABECERA + 100] ^= 1
    ruta.write_bytes(bytes(crudo))
    with cifrado.LectorDescifrado(str(ruta), CLAVE) as lector:
        with pytest.raises(cifrado.ArchivoCorrupto):
            lector.read()


def test_truncar_por_un_limite_de_bloque_se_detecta(tmp_path):
    ruta = _cifrar(tmp_path, _contenido(2 * BLOQUE + 10))
    # Se quita el último bloque entero: lo que queda tiene un tamaño válido,
    # pero el que pasa a ser último no se cifró como último.
    ruta.write_bytes(ruta.read_bytes()[:cifrado.TAMANO_CABECERA + 2 * (BLOQUE + 16)])
    with cifrado.LectorDescifrado(str(ruta), CLAVE) as lector:
        lector.seek(BLOQUE + 1)
        with pytest.raises(cifrado.ArchivoCorrupto):
            lector.read(10)


def test_truncar_dentro_de_una_etiqueta_se_detecta_al_abrir(tmp_path):
    ruta = _cifrar(tmp_path, b"")
    ruta.write_bytes(ruta.read_bytes()[:-3])
    with pytest.raises(cifrado.ArchivoCorrupto):
        cifrado.LectorDescifrado(str(ruta), CLAVE)


def test_un_archivo_en_claro_no_pasa_por_cifrado(tmp_path):
    claro = tmp_path / "falso"
    # Empieza como uno cifrado, pero el envoltorio de la clave no autentica.
    claro.write_bytes(b"HWSE\x01" + b"\x00" * 200)
    assert cifrado.tieneCabecera(str(claro))
    assert not cifrado.esCifradoValido(str(claro), CLAVE)


def test_cifrar_y_descifrar_en_sitio(tmp_path):
    ruta = tmp_path / "archivo"
    datos = _contenido(BLOQUE + 5)
    ruta.write_bytes(datos)

    cifrado.cifrarEnSitio(str(ruta), CLAVE)
    assert cifrado.esCifradoValido(str(ruta), CLAVE)
    cifrado.descifrarEnSitio(str(ruta), CLAVE)
    assert ruta.read_bytes() == datos
    assert [p.name for p in tmp_path.iterdir()] == ["archivo"]


def test_descifrar_en_sitio_con_otra_clave_no_toca_el_archivo(tmp_path):
    ruta = _cifrar(tmp_path, b"hola")
    antes = ruta.read_bytes()
    with pytest.raises(cifrado.ArchivoCorrupto):
        cifrado.descifrarEnSitio(str(ruta), OTRA_CLAVE)
    assert ruta.read_bytes() == antes
    assert not any(p.name.startswith(cifrado.PREFIJO_TEMPORAL) for p in tmp_path.iterdir())


# ── Clave maestra ─────────────────────────────────────────────────────────────

def test_clave_maestra_se_genera_una_vez_y_se_reutiliza(tmp_path):
    primera = cifrado.cargarClaveMaestra(str(tmp_path), None)
    segunda = cifrado.cargarClaveMaestra(str(tmp_path), None)
    assert len(primera) == 32
    assert primera == segunda
    assert (tmp_path / "master_key").read_text().strip() == primera.hex()


def test_clave_maestra_del_entorno_manda(tmp_path):
    assert cifrado.cargarClaveMaestra(str(tmp_path), CLAVE.hex()) == CLAVE
    assert not (tmp_path / "master_key").exists()


@pytest.mark.parametrize("valor", ["corta", "zz" * 32, "ab" * 31])
def test_clave_maestra_invalida_impide_arrancar(tmp_path, valor):
    with pytest.raises(cifrado.ClaveMaestraInvalida):
        cifrado.cargarClaveMaestra(str(tmp_path), valor)


def test_fichero_de_clave_corrupto_impide_arrancar(tmp_path):
    (tmp_path / "master_key").write_text("no-es-hex")
    with pytest.raises(cifrado.ClaveMaestraInvalida):
        cifrado.cargarClaveMaestra(str(tmp_path), None)


# ── Aplicación ────────────────────────────────────────────────────────────────

def _fila(modulo, file_id=1):
    db = sqlite3.connect(modulo.DB_PATH)
    db.row_factory = sqlite3.Row
    try:
        return db.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    finally:
        db.close()


def _en_disco(modulo, file_id=1):
    with open(os.path.join(modulo.UPLOAD_DIR, _fila(modulo, file_id)["stored_name"]), "rb") as f:
        return f.read()


@pytest.fixture
def ana(modulo):
    crear_usuario(modulo, "ana", "contrasena-larga")
    cliente = modulo.app.test_client()
    entrar(cliente, "ana", "contrasena-larga")
    return cliente


@pytest.mark.parametrize("visibility", ["private_me", "private_select"])
def test_subida_privada_queda_cifrada_y_se_descarga_en_claro(modulo, ana, visibility):
    datos = b"contenido privado " * 1000
    subir(ana, "nota.txt", datos, visibility=visibility)

    fila = _fila(modulo)
    assert fila["encrypted"] == 1
    assert fila["size_bytes"] == len(datos)
    assert b"contenido privado" not in _en_disco(modulo)

    respuesta = ana.get("/download/1")
    assert respuesta.status_code == 200
    assert respuesta.data == datos
    assert "nota.txt" in respuesta.headers["Content-Disposition"]


def test_subida_publica_queda_en_claro(modulo, ana):
    subir(ana, "publico.txt", b"hola", visibility="public")
    assert _fila(modulo)["encrypted"] == 0
    assert _en_disco(modulo) == b"hola"


def test_vista_previa_cifrada_con_rangos(modulo, ana):
    datos = _contenido(BLOQUE + 500)
    subir(ana, "video.mp4", datos)

    completa = ana.get("/preview/1")
    assert completa.status_code == 200
    assert completa.mimetype == "video/mp4"
    assert completa.headers["Accept-Ranges"] == "bytes"
    assert completa.data == datos

    parcial = ana.get("/preview/1", headers={"Range": f"bytes={BLOQUE - 10}-{BLOQUE + 9}"})
    assert parcial.status_code == 206
    assert parcial.data == datos[BLOQUE - 10:BLOQUE + 10]
    assert parcial.headers["Content-Range"] == f"bytes {BLOQUE - 10}-{BLOQUE + 9}/{len(datos)}"


def test_los_permisos_siguen_aplicando_al_cifrado(modulo, ana):
    subir(ana, "secreto.txt", b"hola")
    assert modulo.app.test_client().get("/download/1").status_code == 403


def test_hacerlo_publico_lo_descifra_y_privado_lo_vuelve_a_cifrar(modulo, ana):
    subir(ana, "doc.txt", b"hola mundo")

    ana.post("/permissions/1", data={"visibility": "public"})
    assert _fila(modulo)["encrypted"] == 0
    assert _en_disco(modulo) == b"hola mundo"

    ana.post("/permissions/1", data={"visibility": "private_me"})
    assert _fila(modulo)["encrypted"] == 1
    assert b"hola mundo" not in _en_disco(modulo)
    assert ana.get("/download/1").data == b"hola mundo"


# strip_metadata usa Image.getdata(), obsoleto en Pillow 12.3 (se elimina en
# Pillow 14). pytest.ini convierte ese aviso en error dentro de app; aquí se
# deja como aviso porque lo que se prueba es el camino del cifrado, no eso.
@pytest.mark.filterwarnings("default::DeprecationWarning")
def test_quitar_metadatos_de_una_imagen_cifrada(modulo, ana):
    import io

    from PIL import Image

    imagen = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(imagen, format="PNG")
    subir(ana, "foto.png", imagen.getvalue())

    respuesta = ana.post("/strip_metadata/1", follow_redirects=True)
    assert "Metadatos eliminados".encode() in respuesta.data
    assert _fila(modulo)["encrypted"] == 1
    assert cifrado.esCifradoValido(
        os.path.join(modulo.UPLOAD_DIR, _fila(modulo)["stored_name"]), modulo.CLAVE_MAESTRA
    )
    with Image.open(io.BytesIO(ana.get("/download/1").data)) as limpia:
        assert limpia.size == (8, 8)
    assert not [n for n in os.listdir(modulo.UPLOAD_DIR) if n.startswith(".")]


def test_un_fallo_al_limpiar_un_cifrado_no_lo_toca_ni_deja_copias_en_claro(modulo, ana, monkeypatch):
    import io

    from PIL import Image

    imagen = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(imagen, format="PNG")
    subir(ana, "foto.png", imagen.getvalue())
    antes = _en_disco(modulo)

    def explota(*args, **kwargs):
        raise OSError("disco lleno a media escritura")

    monkeypatch.setattr(Image.Image, "save", explota)
    respuesta = ana.post("/strip_metadata/1", follow_redirects=True)

    assert "no se ha modificado" in respuesta.data.decode()
    assert _en_disco(modulo) == antes
    assert not [n for n in os.listdir(modulo.UPLOAD_DIR) if n.startswith(".")]


def test_archivo_cifrado_manipulado_da_error_y_no_basura(modulo, ana):
    subir(ana, "doc.txt", b"hola")
    ruta = os.path.join(modulo.UPLOAD_DIR, _fila(modulo)["stored_name"])
    with open(ruta, "r+b") as f:
        f.seek(30)
        f.write(b"\x00\x00\x00\x00")
    assert ana.get("/download/1").status_code == 500


def test_admin_sincroniza_los_privados_anteriores(modulo):
    # Simula una instalación de antes del cifrado: archivo privado en claro.
    ana = modulo.app.test_client()
    crear_usuario(modulo, "ana", "contrasena-larga")
    entrar(ana, "ana", "contrasena-larga")
    subir(ana, "antiguo.txt", b"de antes", visibility="public")
    subir(ana, "publico.txt", b"sigue publico", visibility="public")
    db = sqlite3.connect(modulo.DB_PATH)
    db.execute("UPDATE files SET visibility = 'private' WHERE id = 1")
    db.commit()
    db.close()

    admin = modulo.app.test_client()
    entrar(admin, "root", "contrasena-de-instalacion")
    assert b"Sin proteger" in admin.get("/admin/cifrado").data

    respuesta = admin.post("/admin/cifrado", follow_redirects=True)
    assert "1 cifrado(s)".encode() in respuesta.data
    assert _fila(modulo, 1)["encrypted"] == 1
    assert b"de antes" not in _en_disco(modulo, 1)
    assert _en_disco(modulo, 2) == b"sigue publico"
    assert ana.get("/download/1").data == b"de antes"

    # Repetirla no vuelve a cifrar nada.
    respuesta = admin.post("/admin/cifrado", follow_redirects=True)
    assert "0 cifrado(s)".encode() in respuesta.data


def test_sincronizar_repara_la_columna_tras_una_caida(modulo, ana):
    subir(ana, "doc.txt", b"hola")
    # Caída entre sustituir el archivo y confirmar la fila.
    db = sqlite3.connect(modulo.DB_PATH)
    db.execute("UPDATE files SET encrypted = 0 WHERE id = 1")
    db.commit()
    db.close()

    admin = modulo.app.test_client()
    entrar(admin, "root", "contrasena-de-instalacion")
    respuesta = admin.post("/admin/cifrado", follow_redirects=True)
    assert "1 corregido(s)".encode() in respuesta.data
    assert _fila(modulo)["encrypted"] == 1
    assert ana.get("/download/1").data == b"hola"


def test_solo_admin_sincroniza(modulo, ana):
    assert ana.post("/admin/cifrado").status_code == 403
    assert ana.get("/admin/cifrado").status_code == 403


# ── Panel ────────────────────────────────────────────────────────────────────

def _panel(modulo):
    admin = modulo.app.test_client()
    entrar(admin, "root", "contrasena-de-instalacion")
    return admin.get("/admin/cifrado").get_data(as_text=True)


def test_panel_con_la_clave_en_el_volumen_no_la_ensena(modulo):
    pagina = _panel(modulo)
    assert "Junto a los archivos" in pagina
    assert cifrado.huellaClave(modulo.CLAVE_MAESTRA) in pagina
    assert modulo.CLAVE_MAESTRA.hex() not in pagina


def test_panel_con_la_clave_en_el_entorno(crear_app):
    clave = "ab" * 32
    pagina = _panel(crear_app(MASTER_KEY=clave))
    assert "en el entorno" in pagina and "Junto a los archivos" not in pagina
    assert clave not in pagina


@pytest.mark.parametrize("contenido, esperado", [
    (None, None), ("", None), ("ab" * 32, "igual"), ("cd" * 32, "distinta"),
    ("basura", "distinta"),
])
def test_estado_clave_detecta_la_copia_en_el_volumen(tmp_path, contenido, esperado):
    if contenido is not None:
        (tmp_path / cifrado.NOMBRE_FICHERO_CLAVE).write_text(contenido)
    clave = "ab" * 32
    estado = cifrado.estadoClave(str(tmp_path), clave, bytes.fromhex(clave))
    assert estado["origen"] == "entorno"
    assert estado["copia"] == esperado


def test_barrido_de_arranque_borra_copias_en_claro_huerfanas(modulo):
    for prefijo in (modulo.PREFIJO_DESCIFRADO, modulo.PREFIJO_LIMPIEZA, cifrado.PREFIJO_TEMPORAL):
        ruta = os.path.join(modulo.UPLOAD_DIR, prefijo + "x")
        with open(ruta, "wb") as f:
            f.write(b"en claro")
        os.utime(ruta, (0, 0))
    modulo.limpiar_temporales_huerfanos()
    assert os.listdir(modulo.UPLOAD_DIR) == []
