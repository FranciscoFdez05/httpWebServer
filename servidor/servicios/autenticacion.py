"""Política de contraseñas y freno a la fuerza bruta en el login."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from servidor.repositorios import RepositorioIntentosLogin

# No pretende ser una lista exhaustiva —para eso hace falta un diccionario de
# millones de entradas—, solo cortar lo que aparece en el primer intento de
# cualquier ataque automatizado.
CONTRASENAS_COMUNES = frozenset({
    "123456", "123456789", "12345678", "1234567890", "12345", "1234567",
    "password", "password1", "password123", "qwerty", "qwerty123", "abc123",
    "111111", "000000", "iloveyou", "admin", "administrador", "administrator",
    "letmein", "welcome", "monkey", "dragon", "sunshine", "princess",
    "contrasena", "contraseña", "contrasena1", "1q2w3e4r", "qwertyuiop",
    "servidor", "usuario", "root", "toor", "test", "invitado", "guest",
    "asdasd", "asdfgh", "zxcvbnm", "666666", "654321", "123123", "888888",
    "barcelona", "realmadrid", "cambiame", "changeme",
})

CARACTERES_DISTINTOS_MINIMOS = 5


def ahora() -> datetime:
    """Instante actual con zona horaria.

    `datetime.utcnow()` está deprecado en 3.12 y además devolvía un datetime
    "ingenuo": la cadena guardada no decía en qué huso estaba, así que no había
    forma de interpretarla sin saberlo de memoria.
    """
    return datetime.now(timezone.utc)


def validarPassword(password: str, username: str, minimo: int) -> str | None:
    """Comprueba una contraseña nueva contra la política.

    Args:
        password: Contraseña propuesta.
        username: Nombre de la cuenta; la contraseña no puede coincidir.
        minimo: Longitud mínima vigente.

    Returns:
        El motivo del rechazo, o None si la contraseña es aceptable.

    Example:
        >>> validarPassword("password123", "ana", 8)
        'Esa contraseña es de las primeras que prueba cualquier ataque. Elige otra.'
    """
    if len(password) < minimo:
        return f"La contraseña debe tener al menos {minimo} caracteres."
    if password.lower() in CONTRASENAS_COMUNES:
        return "Esa contraseña es de las primeras que prueba cualquier ataque. Elige otra."
    if username and password.lower() == username.lower():
        return "La contraseña no puede ser igual al nombre de usuario."
    if len(set(password)) < CARACTERES_DISTINTOS_MINIMOS:
        return "La contraseña repite demasiado los mismos caracteres."
    return None


class ServicioBloqueoLogin:
    """Cuenta los fallos de login por IP y decide cuándo bloquear.

    Se cuenta por IP y no por usuario a propósito: bloquear por nombre de
    usuario deja que cualquiera deje fuera a otra persona sin más que fallar su
    contraseña unas cuantas veces.

    Args:
        repositorio: Donde se guardan los intentos.
        intentosMaximos: Fallos permitidos dentro de la ventana.
        ventanaMinutos: Duración de la ventana.
        reloj: Fuente de la hora actual; inyectable para tests.
    """

    def __init__(self, repositorio: RepositorioIntentosLogin, intentosMaximos: int,
                 ventanaMinutos: int, reloj: Callable[[], datetime] = ahora) -> None:
        self.repositorio = repositorio
        self.intentosMaximos = intentosMaximos
        self.ventana = timedelta(minutes=ventanaMinutos)
        self.reloj = reloj

    def _inicioVentana(self) -> datetime:
        return self.reloj() - self.ventana

    def segundosDeBloqueo(self, ip: str) -> int:
        """Segundos que faltan para que esta IP pueda volver a intentarlo, o 0.

        Solo lee: los intentos fuera de la ventana simplemente no se cuentan, y
        se borran al registrar el siguiente fallo.
        """
        total, primero = self.repositorio.resumenDesde(ip, self._inicioVentana().isoformat())
        if total < self.intentosMaximos or primero is None:
            return 0
        # El bloqueo se levanta cuando el intento más antiguo salga de la ventana.
        try:
            masAntiguo = datetime.fromisoformat(primero)
        except ValueError:
            return 0
        libreEn = masAntiguo + self.ventana
        return max(0, int((libreEn - self.reloj()).total_seconds()))

    def registrarFallo(self, ip: str, username: str) -> None:
        """Apunta un fallo de la IP y purga los que ya no cuentan."""
        self.repositorio.registrar(
            ip, username, self.reloj().isoformat(), self._inicioVentana().isoformat()
        )

    def limpiar(self, ip: str) -> None:
        """Olvida los fallos de la IP tras un login correcto."""
        self.repositorio.limpiar(ip)
