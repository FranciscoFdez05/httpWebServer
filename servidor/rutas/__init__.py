"""Blueprints de la aplicación, uno por área funcional."""

from __future__ import annotations

from flask import Flask

from servidor.rutas import admin, api, auth, ficheros, https

BLUEPRINTS = (auth.bp, ficheros.bp, admin.bp, https.bp, api.bp)


def registrar(app: Flask) -> None:
    """Registra todos los blueprints en la aplicación."""
    for blueprint in BLUEPRINTS:
        app.register_blueprint(blueprint)
