"""The other tests use SQLite, so these cover what only matters with Postgres."""
from sqlalchemy import create_engine

import database


def test_production_url_works_with_the_installed_driver():
    """SQLAlchemy 2.1 switched postgresql:// to a driver we don't install, and every deploy failed."""
    engine = create_engine("postgresql://u:p@localhost/x")  # doesn't connect
    assert engine.dialect.driver == "psycopg2"


def test_errors_do_not_include_patient_data():
    assert database.engine.hide_parameters is True
