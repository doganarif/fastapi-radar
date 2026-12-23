"""Log records, stored with the request they belong to."""

import logging

import pytest
from sqlalchemy import create_engine, text

from fastapi_radar.models import CapturedLog


@pytest.fixture
def logger(radar):
    logger = logging.getLogger("shop")
    handler = radar.attach_logger(logger)
    yield logger
    logger.removeHandler(handler)


@pytest.fixture
def stored(radar):
    def read():
        with radar.get_session() as session:
            return session.query(CapturedLog).order_by(CapturedLog.id).all()

    return read


def test_record_is_stored_with_its_origin(logger, stored):
    logger.warning("stock is low: %s", 3)

    (log,) = stored()
    assert (log.level, log.logger_name, log.message) == ("WARNING", "shop", "stock is low: 3")
    assert log.pathname.endswith("test_log_handler.py")
    assert log.func_name == "test_record_is_stored_with_its_origin"
    assert log.request_id is None


def test_traceback_is_stored_beside_the_message(logger, stored):
    try:
        raise ValueError("boom")
    except ValueError:
        logger.exception("could not pay")

    (log,) = stored()
    assert log.message == "could not pay"
    assert "ValueError: boom" in log.exc_info


def test_secrets_are_removed(logger, stored):
    logger.info('sent {"password": "hunter2"}')

    assert "hunter2" not in stored()[0].message


def test_records_written_during_a_request_belong_to_it(app, client, logger, last_request):
    @app.get("/orders")
    def orders():
        logger.info("loading orders")

    client.get("/orders")

    assert [log["message"] for log in last_request()["logs"]] == ["loading orders"]


def test_custom_format_and_level(radar, stored):
    logger = logging.getLogger("shop.custom")
    handler = radar.attach_logger(logger, level=logging.WARNING)
    handler.setFormatter(logging.Formatter("[%(levelname)s] %(message)s"))
    try:
        logger.info("ignored")
        logger.error("kept")
    finally:
        logger.removeHandler(handler)

    assert [log.message for log in stored()] == ["[ERROR] kept"]


def test_logging_storage_queries_does_not_recurse(radar, storage_engine, stored):
    engine_logger = logging.getLogger("sqlalchemy.engine")
    handler = radar.attach_logger(engine_logger, level=logging.INFO)
    try:
        with storage_engine.connect():
            pass
        logging.getLogger("sqlalchemy.engine.Engine").info("SELECT 1")
        with radar.get_session() as session:
            session.query(CapturedLog).count()
    finally:
        engine_logger.removeHandler(handler)
        engine_logger.setLevel(logging.NOTSET)

    assert [log.message for log in stored()] == ["SELECT 1"]


def test_attach_logger_only_lowers_the_level(radar):
    verbose, quiet = logging.getLogger("shop.verbose"), logging.getLogger("shop.quiet")
    verbose.setLevel(logging.DEBUG)
    quiet.setLevel(logging.ERROR)
    for logger in (verbose, quiet):
        logger.removeHandler(radar.attach_logger(logger, level=logging.INFO))

    assert (verbose.level, quiet.level) == (logging.DEBUG, logging.INFO)


def test_storage_failure_does_not_reach_the_app(radar, logger, capsys):
    radar.drop_tables()

    logger.info("still running")

    assert "Traceback" in capsys.readouterr().err  # logging's own error report


def test_the_log_of_sqlalchemy_has_no_parameters(radar):
    engine_logger = logging.getLogger("sqlalchemy.engine")
    handler = radar.attach_logger(engine_logger)
    with create_engine("sqlite://", echo=True).connect() as connection:
        for _ in range(2):
            connection.execute(text("SELECT :a"), {"a": "private"})
        connection.exec_driver_sql("SELECT ?", ("private",))
    engine_logger.removeHandler(handler)

    with radar.get_session() as session:
        messages = [log.message for log in session.query(CapturedLog)]
    assert sum(message.endswith("] [parameters hidden]") for message in messages) == 3
    assert "private" not in str(messages)
