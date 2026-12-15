"""Que cada página siga renderizando.

Al mover el JavaScript a static/app.js se tocaron las ocho plantillas. Un fallo
ahí no es un error de Python: es un 500 en una página concreta que nadie ve
hasta que alguien entra en ella. Estos tests entran en todas.
"""

import re

from conftest import crear_usuario, entrar, subir


def test_todas_las_paginas_responden(modulo):
    crear_usuario(modulo, "jefe", "contrasena-larga", admin=True)
    cliente = modulo.app.test_client()
    entrar(cliente, "jefe", "contrasena-larga")
    subir(cliente, "x.txt", b"hola")

    for ruta in ("/", "/upload", "/admin", "/change_password", "/permissions/1"):
        respuesta = cliente.get(ruta)
        assert respuesta.status_code == 200, f"{ruta} devolvió {respuesta.status_code}"


def test_paginas_sin_sesion(crear_app):
    modulo = crear_app()
    cliente = modulo.app.test_client()
    assert cliente.get("/").status_code == 200
    assert cliente.get("/login").status_code == 200


def test_setup_renderiza_en_instalacion_virgen(crear_app):
    modulo = crear_app(sin_admin=True)
    assert modulo.app.test_client().get("/setup").status_code == 200


DATOS_ALTA = {
    "username": "root",
    "password": "Zk7-quimera-Lp",
    "confirm_password": "Zk7-quimera-Lp",
}


def test_setup_deja_la_sesion_iniciada(crear_app):
    cliente = crear_app(sin_admin=True).app.test_client()
    respuesta = cliente.post("/setup", data=DATOS_ALTA, follow_redirects=True)
    assert "Cerrar sesión" in respuesta.text
    assert "Cuenta de administrador creada" in respuesta.text


def test_setup_repetido_tambien_inicia_sesion(crear_app):
    """Doble clic: la segunda petición sale sin la cookie que dio la primera."""
    modulo = crear_app(sin_admin=True)
    modulo.app.test_client().post("/setup", data=DATOS_ALTA)
    respuesta = modulo.app.test_client().post("/setup", data=DATOS_ALTA, follow_redirects=True)
    assert "Cerrar sesión" in respuesta.text


def test_setup_simultaneo_tambien_inicia_sesion(crear_app, monkeypatch):
    """Dos workers a la vez: ambos ven que no hay admin y uno choca al insertar."""
    modulo = crear_app(sin_admin=True)
    modulo.app.test_client().post("/setup", data=DATOS_ALTA)
    respuestas = iter([False])
    existeAdmin = modulo.admin_exists
    monkeypatch.setattr(modulo, "admin_exists", lambda: next(respuestas, None) is not False and existeAdmin())
    respuesta = modulo.app.test_client().post("/setup", data=DATOS_ALTA, follow_redirects=True)
    assert "Cerrar sesión" in respuesta.text


def test_setup_repetido_exige_la_contrasena(crear_app):
    modulo = crear_app(sin_admin=True)
    modulo.app.test_client().post("/setup", data=DATOS_ALTA)
    otra = dict(DATOS_ALTA, password="Otra-clave-99", confirm_password="Otra-clave-99")
    respuesta = modulo.app.test_client().post("/setup", data=otra, follow_redirects=True)
    assert "Cerrar sesión" not in respuesta.text
    assert "Usuario o contraseña incorrectos" in respuesta.text


def test_las_paginas_cargan_el_javascript_externo(modulo, cliente):
    """Si base.html deja de incluir app.js, la interfaz se queda muerta: los
    modales no abren y el formulario de subida pierde la barra de progreso."""
    cuerpo = cliente.get("/login").data.decode()
    assert "/static/app.js" in cuerpo
    assert cliente.get("/static/app.js").status_code == 200


def test_las_paginas_enlazan_el_favicon(cliente):
    """El tipo importa: si el SVG no sale como image/svg+xml, con nosniff el
    navegador lo descarta y la pestaña vuelve al icono genérico."""
    cuerpo = cliente.get("/login").data.decode()
    assert "/static/favicon.svg" in cuerpo
    respuesta = cliente.get("/static/favicon.svg")
    assert respuesta.status_code == 200
    assert respuesta.mimetype == "image/svg+xml"


def test_la_url_del_favicon_lleva_la_version(modulo, cliente):
    """Los navegadores guardan el favicon por URL, también cuando falló: sin la
    versión, quien entró antes de que existiera seguiría viendo el genérico."""
    cuerpo = cliente.get("/login").data.decode()
    enlace = re.search(r'<link rel="icon"[^>]*href="([^"]+)"', cuerpo)
    assert enlace is not None
    version = cliente.get("/api/health").get_json()["version"]
    assert enlace.group(1) == f"/static/favicon.svg?v={version}"
    assert cliente.get(enlace.group(1)).status_code == 200


def test_los_botones_llevan_los_datos_que_espera_app_js(modulo):
    """app.js lee los datos de atributos data-*; antes iban como argumentos de
    un onclick. Si la plantilla y el script dejan de coincidir, el botón deja
    de hacer nada sin ningún error visible."""
    crear_usuario(modulo, "ana", "contrasena-larga")
    cliente = modulo.app.test_client()
    entrar(cliente, "ana", "contrasena-larga")
    subir(cliente, "foto.png", b"\x89PNG\r\n\x1a\n", visibility="public")

    cuerpo = cliente.get("/").data.decode()
    assert 'data-action="preview"' in cuerpo
    assert 'data-action="props"' in cuerpo
    assert 'data-file-id="1"' in cuerpo
    assert 'data-mime="image/png"' in cuerpo


def test_el_minimo_de_contrasena_llega_a_los_formularios(crear_app):
    """El minlength del formulario y lo que valida el servidor tienen que decir
    lo mismo; si no, el navegador acepta y el servidor rechaza."""
    modulo = crear_app(sin_admin=True, MIN_PASSWORD_LENGTH=14)
    cuerpo = modulo.app.test_client().get("/setup").data.decode()
    assert 'minlength="14"' in cuerpo
    assert "al menos 14" in cuerpo


def test_la_version_sale_en_el_pie(modulo, cliente):
    """Poder ver de un vistazo qué versión está sirviendo el servidor evita la
    duda de si una actualización llegó a aplicarse."""
    cuerpo = cliente.get("/login").data.decode()
    assert f"httpWebServer v{modulo.__version__}" in cuerpo


def test_la_version_del_pie_es_la_misma_que_la_de_health(modulo, cliente):
    """Son la misma constante; si alguien las separara, el pie diría una cosa y
    docker-update.sh comprobaría otra."""
    del_pie = modulo.__version__
    de_health = cliente.get("/api/health").get_json()["version"]
    assert del_pie == de_health


def test_la_portada_lleva_el_buscador_y_los_datos_de_filtrado(modulo):
    """El buscador filtra en el navegador leyendo atributos data-* de cada
    fila. Si la plantilla deja de pintarlos, el filtro oculta todo o nada sin
    ningún error visible."""
    crear_usuario(modulo, "ana", "contrasena-larga")
    cliente = modulo.app.test_client()
    entrar(cliente, "ana", "contrasena-larga")
    subir(cliente, "foto.png", b"\x89PNG\r\n\x1a\n", visibility="public")

    cuerpo = cliente.get("/").data.decode()
    for idElemento in ("file-filters", "filtro-nombre", "filtro-tipo", "filtro-visibilidad",
                       "filtro-uploader", "filtro-orden", "filtro-limpiar", "file-rows"):
        assert f'id="{idElemento}"' in cuerpo, idElemento
    assert 'data-nombre="foto.png"' in cuerpo
    assert 'data-uploader="ana"' in cuerpo
    assert 'data-size="8"' in cuerpo
    assert 'data-fecha="' in cuerpo
    assert '<option value="ana">ana</option>' in cuerpo


def test_sin_archivos_no_se_pinta_el_buscador(crear_app):
    """Con la lista vacía no hay nada que filtrar."""
    cuerpo = crear_app().app.test_client().get("/").data.decode()
    assert 'id="file-filters"' not in cuerpo
