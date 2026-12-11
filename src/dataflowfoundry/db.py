import psycopg

from dataflowfoundry.config import DbSettings


def connect(settings: DbSettings, *, autocommit: bool = False) -> psycopg.Connection:
    return psycopg.connect(
        host=settings.host,
        port=settings.port,
        dbname=settings.dbname,
        user=settings.user,
        password=settings.password,
        connect_timeout=10,
        autocommit=autocommit,
    )
