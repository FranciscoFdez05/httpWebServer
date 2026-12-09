"""Excepciones del dominio.

Los servicios lanzan estas excepciones con un mensaje ya escrito para el
usuario final; las rutas solo las capturan y lo muestran. Así la lógica de
negocio no depende de Flask (no hace `flash`) y se puede probar sin peticiones.
"""

from __future__ import annotations


class ErrorServidor(Exception):
    """Base de los errores esperables del servidor.

    Args:
        mensaje: Texto listo para mostrar al usuario.
    """

    def __init__(self, mensaje: str) -> None:
        super().__init__(mensaje)
        self.mensaje = mensaje


class ErrorSubida(ErrorServidor):
    """Una subida no se puede completar (disco lleno, cuota superada)."""


class ErrorMetadatos(ErrorServidor):
    """No se pudieron eliminar los metadatos de un fichero."""


class TipoNoSoportado(ErrorMetadatos):
    """El tipo de fichero no admite eliminación de metadatos."""
