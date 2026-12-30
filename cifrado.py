"""Cifrado en disco de los archivos privados.

Lógica sin Flask: app.py decide cuándo cifrar o descifrar y este módulo sabe
cómo. Los tests lo prueban sin levantar la aplicación.

Esquema (cifrado de sobre):
    · Una clave maestra de 256 bits por instalación (MASTER_KEY en el entorno
      o el fichero data/master_key, generado la primera vez).
    · Cada archivo lleva su propia clave aleatoria (DEK), envuelta con la
      maestra con AES-256-GCM y guardada en la cabecera del propio archivo.
      Así el archivo es autosuficiente: no depende de que su fila de la base
      de datos sobreviva para poder descifrarse.
    · El contenido se cifra en bloques de 1 MiB, cada uno con AES-256-GCM y
      su propia etiqueta. Por bloques y no de una vez para poder cifrar y
      descifrar en streaming (sin cargar un vídeo de varios GB en memoria) y
      para servir rangos (Range) descifrando solo los bloques que tocan.

Formato del archivo:

    cabecera (76 bytes)
        magic "HWSE" (4) | versión (1) | tamaño de bloque (4, big-endian)
        | prefijo de nonce (7) | nonce del envoltorio (12) | DEK envuelta (48)
    bloques
        bloque_i = AES-GCM(DEK, nonce_i, texto_i, aad=cabecera[:16])
        nonce_i  = prefijo (7) | i (4, big-endian) | 1 si es el último, si no 0

El indicador de último bloque va en el nonce para que truncar el archivo por
el límite de un bloque no pase desapercibido: el nuevo último bloque se cifró
como "no último" y su etiqueta deja de cuadrar. Un archivo vacío lleva un
único bloque vacío (solo la etiqueta) por el mismo motivo.

Rotar la clave maestra no está soportado: perderla, o cambiarla, deja los
archivos cifrados ilegibles.
"""

from __future__ import annotations

import base64
import hmac
import logging
import os
import secrets
import struct
import tempfile
from collections.abc import Iterator

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

log = logging.getLogger("httpWebServer")

MAGIC = b"HWSE"
VERSION = 1
TAMANO_BLOQUE = 1024 * 1024
BYTES_CLAVE = 32
BYTES_ETIQUETA = 16
BYTES_PREFIJO_NONCE = 7
BYTES_NONCE = 12

_FORMATO_FIJO = ">4sBI7s"           # magic, versión, tamaño de bloque, prefijo
TAMANO_FIJO = struct.calcsize(_FORMATO_FIJO)
TAMANO_DEK_ENVUELTA = BYTES_CLAVE + BYTES_ETIQUETA
TAMANO_CABECERA = TAMANO_FIJO + BYTES_NONCE + TAMANO_DEK_ENVUELTA

# Contexto distinto para el envoltorio y para los bloques: aunque nunca se usa
# la misma clave en los dos papeles, separar los AAD lo deja explícito.
AAD_ENVOLTORIO = b"httpWebServer/dek/v1|"

NOMBRE_FICHERO_CLAVE = "master_key"
PREFIJO_TEMPORAL = ".cifrando-"


class ErrorCifrado(Exception):
    """Error de cifrado con un mensaje apto para el usuario.

    Attributes:
        mensaje: Texto que se puede enseñar en la interfaz.
    """

    def __init__(self, mensaje: str) -> None:
        super().__init__(mensaje)
        self.mensaje = mensaje


class ClaveMaestraInvalida(ErrorCifrado):
    """MASTER_KEY o data/master_key no contienen una clave válida."""


class ArchivoCorrupto(ErrorCifrado):
    """El archivo no tiene el formato esperado, se ha manipulado, o se cifró
    con otra clave maestra."""


# ── Clave maestra ─────────────────────────────────────────────────────────────

def cargarClaveMaestra(dataDir: str, desdeEntorno: str | None) -> bytes:
    """Clave maestra: la del entorno o una generada y persistida en disco.

    La creación es atómica (temporal con permisos 600 enlazado con el nombre
    final, que falla si ya existe). A diferencia de la clave de sesión, aquí
    NO hay camino de reserva que sobrescriba: si dos procesos llegaran a usar
    claves distintas, lo que cifrara uno sería ilegible para siempre.

    Args:
        dataDir: Directorio de datos.
        desdeEntorno: MASTER_KEY del entorno (64 caracteres hexadecimales), o
            None para usar el fichero.

    Returns:
        Los 32 bytes de la clave.

    Raises:
        ClaveMaestraInvalida: Si la clave del entorno o del fichero no es
            válida. Es un error de arranque a propósito: seguir con otra clave
            dejaría inaccesibles los archivos ya cifrados.

    Example:
        >>> clave = cargarClaveMaestra("/data", None)  # doctest: +SKIP
        >>> len(clave)
        32
    """
    if desdeEntorno:
        return _decodificarClave(desdeEntorno, "MASTER_KEY")
    ruta = os.path.join(dataDir, NOMBRE_FICHERO_CLAVE)
    existente = _leerFicheroClave(ruta)
    if existente is not None:
        return existente
    nueva = secrets.token_bytes(BYTES_CLAVE)
    descriptor, temporal = tempfile.mkstemp(dir=dataDir, prefix=".master_key-")
    try:
        with os.fdopen(descriptor, "w", encoding="ascii") as salida:
            salida.write(nueva.hex())
        try:
            os.link(temporal, ruta)
        except FileExistsError:
            otra = _leerFicheroClave(ruta)
            if otra is None:
                raise ClaveMaestraInvalida(f"{ruta} existe pero está vacío.") from None
            return otra
    finally:
        os.remove(temporal)
    log.warning(
        "Clave maestra de cifrado generada en %s. Haz copia de ella APARTE de "
        "las subidas: sin ella, los archivos privados no se pueden recuperar.",
        ruta,
    )
    return nueva


def leerClaveMaestra(dataDir: str, desdeEntorno: str | None) -> bytes | None:
    """La clave maestra que ya exista, sin generar ninguna.

    Para las herramientas que trabajan con la aplicación parada: crear una clave
    ahí dejaría una que no descifra nada.

    Raises:
        ClaveMaestraInvalida: Si la que hay no es válida.
    """
    if desdeEntorno:
        return _decodificarClave(desdeEntorno, "MASTER_KEY")
    return _leerFicheroClave(os.path.join(dataDir, NOMBRE_FICHERO_CLAVE))


def cifrarTexto(texto: str, claveMaestra: bytes, contexto: bytes) -> str:
    """Cifra un texto corto para guardarlo en la base de datos.

    Args:
        contexto: Para qué y de quién es. Descifrar exige el mismo, así que un
            valor copiado a otra fila no se puede usar.
    """
    nonce = secrets.token_bytes(BYTES_NONCE)
    cifradoConEtiqueta = AESGCM(claveMaestra).encrypt(nonce, texto.encode("utf-8"), contexto)
    return base64.b64encode(nonce + cifradoConEtiqueta).decode("ascii")


def descifrarTexto(guardado: str, claveMaestra: bytes, contexto: bytes) -> str:
    """Inversa de `cifrarTexto`.

    Raises:
        ErrorCifrado: Si se cifró con otra clave o contexto, o está dañado.
    """
    try:
        crudo = base64.b64decode(guardado, validate=True)
        return AESGCM(claveMaestra).decrypt(
            crudo[:BYTES_NONCE], crudo[BYTES_NONCE:], contexto).decode("utf-8")
    except (InvalidTag, ValueError):
        raise ErrorCifrado("No se puede descifrar: la clave maestra ha cambiado.") from None


def _leerFicheroClave(ruta: str) -> bytes | None:
    try:
        with open(ruta, encoding="ascii") as entrada:
            contenido = entrada.read().strip()
    except FileNotFoundError:
        return None
    if not contenido:
        return None
    return _decodificarClave(contenido, ruta)


def _decodificarClave(texto: str, origen: str) -> bytes:
    try:
        clave = bytes.fromhex(texto.strip())
    except ValueError:
        clave = b""
    if len(clave) != BYTES_CLAVE:
        raise ClaveMaestraInvalida(
            f"{origen} debe ser una clave de {BYTES_CLAVE * 2} caracteres hexadecimales."
        )
    return clave


def huellaClave(claveMaestra: bytes) -> str:
    """Identificador corto y no reversible de la clave, para el registro.

    Sirve para comprobar de un vistazo si dos arranques usan la misma clave
    sin escribir la clave en ningún sitio.
    """
    return hmac.new(claveMaestra, b"httpWebServer/huella", "sha256").hexdigest()[:12]


def estadoClave(dataDir: str, desdeEntorno: str | None, enUso: bytes) -> dict[str, str | None]:
    """De dónde sale la clave maestra, sin enseñarla.

    Args:
        dataDir: Directorio de datos.
        desdeEntorno: MASTER_KEY del entorno, o None si no está fijada.
        enUso: Clave con la que arrancó la aplicación.

    Returns:
        ``origen`` ("entorno" o "fichero"), ``ruta`` del fichero, ``huella`` y
        ``copia``: con la clave en el entorno, si en el directorio de datos
        queda un fichero con la misma ("igual") o con otra ("distinta"); None
        si no queda ninguno.
    """
    ruta = os.path.join(dataDir, NOMBRE_FICHERO_CLAVE)
    copia = None
    if desdeEntorno:
        try:
            enFichero = _leerFicheroClave(ruta)
            if enFichero is not None:
                copia = "igual" if hmac.compare_digest(enFichero, enUso) else "distinta"
        except (ClaveMaestraInvalida, OSError, ValueError):
            # Hay algo que no se entiende: se trata como otra clave para no
            # aconsejar borrarlo.
            copia = "distinta"
    return {
        "origen": "entorno" if desdeEntorno else "fichero",
        "ruta": ruta,
        "huella": huellaClave(enUso),
        "copia": copia,
    }


# ── Formato ───────────────────────────────────────────────────────────────────

def _nonceBloque(prefijo: bytes, indice: int, ultimo: bool) -> bytes:
    return prefijo + struct.pack(">IB", indice, 1 if ultimo else 0)


def _crearCabecera(claveMaestra: bytes, dek: bytes) -> tuple[bytes, bytes]:
    """Cabecera nueva y la parte de ella que autentica cada bloque."""
    fija = struct.pack(_FORMATO_FIJO, MAGIC, VERSION, TAMANO_BLOQUE,
                       secrets.token_bytes(BYTES_PREFIJO_NONCE))
    nonceEnvoltorio = secrets.token_bytes(BYTES_NONCE)
    envuelta = AESGCM(claveMaestra).encrypt(nonceEnvoltorio, dek, AAD_ENVOLTORIO + fija)
    return fija + nonceEnvoltorio + envuelta, fija


class _Cabecera:
    """Cabecera ya validada y con la DEK desenvuelta."""

    def __init__(self, crudo: bytes, claveMaestra: bytes) -> None:
        if len(crudo) != TAMANO_CABECERA:
            raise ArchivoCorrupto("El archivo cifrado está truncado.")
        magic, version, tamanoBloque, prefijo = struct.unpack(
            _FORMATO_FIJO, crudo[:TAMANO_FIJO]
        )
        if magic != MAGIC or version != VERSION or tamanoBloque <= 0:
            raise ArchivoCorrupto("El archivo no tiene el formato de cifrado esperado.")
        nonceEnvoltorio = crudo[TAMANO_FIJO:TAMANO_FIJO + BYTES_NONCE]
        envuelta = crudo[TAMANO_FIJO + BYTES_NONCE:]
        self.fija = crudo[:TAMANO_FIJO]
        try:
            dek = AESGCM(claveMaestra).decrypt(nonceEnvoltorio, envuelta,
                                               AAD_ENVOLTORIO + self.fija)
        except InvalidTag:
            raise ArchivoCorrupto(
                "No se puede descifrar el archivo: la clave maestra no es la "
                "que se usó para cifrarlo, o el archivo está dañado."
            ) from None
        self.aes = AESGCM(dek)
        self.tamanoBloque = tamanoBloque
        self.prefijo = prefijo


def tamanoDescifrado(tamanoCifrado: int, tamanoBloque: int = TAMANO_BLOQUE) -> int:
    """Tamaño del contenido original a partir del tamaño en disco.

    Args:
        tamanoCifrado: Bytes del archivo cifrado, cabecera incluida.
        tamanoBloque: Tamaño de bloque con el que se cifró.

    Returns:
        Bytes del contenido descifrado.

    Raises:
        ArchivoCorrupto: Si el tamaño no puede corresponder a ningún archivo
            cifrado (truncado a mitad de una etiqueta, sin bloques...).

    Example:
        >>> tamanoDescifrado(TAMANO_CABECERA + 16)
        0
    """
    cuerpo = tamanoCifrado - TAMANO_CABECERA
    completos, resto = divmod(cuerpo, tamanoBloque + BYTES_ETIQUETA)
    if cuerpo < BYTES_ETIQUETA or (resto and resto < BYTES_ETIQUETA):
        raise ArchivoCorrupto("El archivo cifrado está truncado.")
    if resto == 0:
        return completos * tamanoBloque
    return completos * tamanoBloque + resto - BYTES_ETIQUETA


# ── Cifrar y descifrar archivos completos ─────────────────────────────────────

def _bloquesConMarcaDeUltimo(entrada, tamano: int) -> Iterator[tuple[bytes, bool]]:
    """Lee por bloques sabiendo cuál es el último (lee uno por delante).

    Un archivo vacío produce un único bloque vacío marcado como último.
    """
    actual = entrada.read(tamano)
    while True:
        siguiente = entrada.read(tamano) if len(actual) == tamano else b""
        ultimo = not siguiente
        yield actual, ultimo
        if ultimo:
            return
        actual = siguiente


def cifrarArchivo(origen: str, destino: str, claveMaestra: bytes) -> None:
    """Cifra `origen` en `destino` con una clave de archivo nueva.

    Args:
        origen: Archivo en claro.
        destino: Archivo cifrado que se crea (o sobrescribe).
        claveMaestra: Clave maestra de la instalación.
    """
    dek = AESGCM.generate_key(bit_length=BYTES_CLAVE * 8)
    cabecera, aad = _crearCabecera(claveMaestra, dek)
    aes = AESGCM(dek)
    prefijo = aad[-BYTES_PREFIJO_NONCE:]
    with open(origen, "rb") as entrada, open(destino, "wb") as salida:
        salida.write(cabecera)
        for indice, (bloque, ultimo) in enumerate(
            _bloquesConMarcaDeUltimo(entrada, TAMANO_BLOQUE)
        ):
            salida.write(aes.encrypt(_nonceBloque(prefijo, indice, ultimo), bloque, aad))


def descifrarArchivo(origen: str, destino: str, claveMaestra: bytes) -> None:
    """Descifra `origen` en `destino`.

    Raises:
        ArchivoCorrupto: Si el archivo está dañado, manipulado o se cifró con
            otra clave. `destino` puede quedar a medias: quien llama decide
            qué hacer con él.
    """
    with LectorDescifrado(origen, claveMaestra) as lector, open(destino, "wb") as salida:
        while True:
            trozo = lector.read(TAMANO_BLOQUE)
            if not trozo:
                return
            salida.write(trozo)


def _transformarEnSitio(ruta: str, claveMaestra: bytes, cifrar: bool) -> None:
    """Sustituye `ruta` por su versión cifrada o descifrada sin arriesgarla.

    Mismo patrón que la limpieza de metadatos: temporal en el MISMO
    directorio (os.replace solo es atómico dentro de un sistema de ficheros)
    y sustitución al final. Si algo falla, el original queda intacto.
    """
    descriptor, temporal = tempfile.mkstemp(dir=os.path.dirname(ruta), prefix=PREFIJO_TEMPORAL)
    os.close(descriptor)
    try:
        if cifrar:
            cifrarArchivo(ruta, temporal, claveMaestra)
        else:
            descifrarArchivo(ruta, temporal, claveMaestra)
        os.chmod(temporal, 0o644)
        os.replace(temporal, ruta)
    except BaseException:
        _borrarSinFallar(temporal)
        raise


def cifrarEnSitio(ruta: str, claveMaestra: bytes) -> None:
    """Cifra el archivo de `ruta` y lo sustituye de forma atómica."""
    _transformarEnSitio(ruta, claveMaestra, cifrar=True)


def descifrarEnSitio(ruta: str, claveMaestra: bytes) -> None:
    """Descifra el archivo de `ruta` y lo sustituye de forma atómica.

    Raises:
        ArchivoCorrupto: Si no se puede descifrar; el archivo no se toca.
    """
    _transformarEnSitio(ruta, claveMaestra, cifrar=False)


def esCifradoValido(ruta: str, claveMaestra: bytes) -> bool:
    """Si `ruta` es un archivo cifrado con ESTA clave maestra.

    Solo mira la cabecera: el envoltorio de la DEK está autenticado, así que
    un archivo en claro que casualmente empiece por "HWSE" no pasa.
    """
    try:
        with open(ruta, "rb") as entrada:
            _Cabecera(entrada.read(TAMANO_CABECERA), claveMaestra)
    except (OSError, ArchivoCorrupto):
        return False
    return True


def tieneCabecera(ruta: str) -> bool:
    """Si `ruta` empieza como un archivo cifrado, sea cual sea su clave.

    Junto con `esCifradoValido` distingue "en claro" de "cifrado con otra
    clave": en el segundo caso no hay que volver a cifrarlo.
    """
    try:
        with open(ruta, "rb") as entrada:
            inicio = entrada.read(len(MAGIC) + 1)
    except OSError:
        return False
    return inicio == MAGIC + bytes([VERSION])


def _borrarSinFallar(ruta: str) -> None:
    try:
        os.remove(ruta)
    except FileNotFoundError:
        pass
    except OSError as exc:
        log.warning("No se pudo borrar el temporal %s: %s", ruta, exc)


# ── Lectura con acceso aleatorio ──────────────────────────────────────────────

class LectorDescifrado:
    """Objeto tipo fichero (solo lectura, con seek) sobre un archivo cifrado.

    Descifra bajo demanda solo el bloque donde cae la posición actual, así que
    servir un rango de un vídeo grande cuesta lo mismo que ese rango.

    No hereda de io.RawIOBase a propósito: esa clase define fileno() (que
    lanzaría UnsupportedOperation), y gunicorn, al ver un fileno, intentaría
    mandar el archivo con sendfile() tal cual, es decir, cifrado. Sin el
    atributo, gunicorn y Werkzeug lo recorren con read().

    Args:
        ruta: Archivo cifrado.
        claveMaestra: Clave maestra de la instalación.

    Raises:
        ArchivoCorrupto: Al abrir, si la cabecera o el tamaño no cuadran con
            la clave; al leer, si un bloque está manipulado.

    Example:
        >>> with LectorDescifrado("/data/uploads/abc", clave) as f:  # doctest: +SKIP
        ...     f.seek(1000)
        ...     f.read(10)
    """

    def __init__(self, ruta: str, claveMaestra: bytes) -> None:
        self._fichero = open(ruta, "rb")  # noqa: SIM115 - se cierra en close()
        try:
            self._cabecera = _Cabecera(self._fichero.read(TAMANO_CABECERA), claveMaestra)
            tamanoCifrado = os.fstat(self._fichero.fileno()).st_size
            self.tamano = tamanoDescifrado(tamanoCifrado, self._cabecera.tamanoBloque)
        except BaseException:
            self._fichero.close()
            raise
        bloque = self._cabecera.tamanoBloque
        self._ultimoIndice = max(0, -(-self.tamano // bloque) - 1)
        self._posicion = 0
        self._indiceEnCache = -1
        self._bloqueEnCache = b""

    # El protocolo de fichero que usan Werkzeug (FileWrapper, _RangeWrapper)
    # y gunicorn: read, seek, tell, seekable y close.

    def seekable(self) -> bool:
        """Siempre: el acceso aleatorio es la razón de ser de esta clase."""
        return True

    def readable(self) -> bool:
        """Siempre."""
        return True

    def tell(self) -> int:
        """Posición actual en el contenido descifrado."""
        return self._posicion

    def seek(self, desplazamiento: int, desde: int = os.SEEK_SET) -> int:
        """Mueve la posición (en bytes del contenido descifrado)."""
        if desde == os.SEEK_SET:
            nueva = desplazamiento
        elif desde == os.SEEK_CUR:
            nueva = self._posicion + desplazamiento
        elif desde == os.SEEK_END:
            nueva = self.tamano + desplazamiento
        else:
            raise ValueError(f"whence no válido: {desde}")
        if nueva < 0:
            raise ValueError("Posición negativa")
        self._posicion = nueva
        return nueva

    def read(self, tamano: int = -1) -> bytes:
        """Lee hasta `tamano` bytes descifrados (todo lo que quede si es < 0)."""
        if tamano is None or tamano < 0:
            tamano = self.tamano - self._posicion
        partes = []
        while tamano > 0 and self._posicion < self.tamano:
            indice, desplazamiento = divmod(self._posicion, self._cabecera.tamanoBloque)
            bloque = self._bloque(indice)
            trozo = bloque[desplazamiento:desplazamiento + tamano]
            partes.append(trozo)
            self._posicion += len(trozo)
            tamano -= len(trozo)
        return b"".join(partes)

    def _bloque(self, indice: int) -> bytes:
        if indice != self._indiceEnCache:
            tamanoBloqueCifrado = self._cabecera.tamanoBloque + BYTES_ETIQUETA
            self._fichero.seek(TAMANO_CABECERA + indice * tamanoBloqueCifrado)
            cifrado = self._fichero.read(tamanoBloqueCifrado)
            ultimo = indice == self._ultimoIndice
            nonce = _nonceBloque(self._cabecera.prefijo, indice, ultimo)
            try:
                self._bloqueEnCache = self._cabecera.aes.decrypt(
                    nonce, cifrado, self._cabecera.fija
                )
            except InvalidTag:
                raise ArchivoCorrupto(
                    "El archivo cifrado está dañado o ha sido manipulado."
                ) from None
            self._indiceEnCache = indice
        return self._bloqueEnCache

    def close(self) -> None:
        """Cierra el archivo y suelta el bloque en claro de la memoria."""
        self._fichero.close()
        self._bloqueEnCache = b""
        self._indiceEnCache = -1

    @property
    def closed(self) -> bool:
        """Si ya se cerró."""
        return self._fichero.closed

    def __enter__(self) -> LectorDescifrado:
        return self

    def __exit__(self, *excepcion: object) -> None:
        self.close()
