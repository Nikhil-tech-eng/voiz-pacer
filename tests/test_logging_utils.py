from pacer.logging_utils import setup_logging


def test_logging_filter_redacts_phone_numbers_and_inr_amounts(tmp_path):
    path = tmp_path / "pacer.log"
    logger = setup_logging(str(path))
    logger.info("borrower=1 phone=9876543210 due=INR 30,140.50")
    try:
        raise RuntimeError("phone 9876543210 amount INR 30,140.50")
    except RuntimeError:
        logger.exception("vendor failure borrower=1")
    for handler in logger.handlers:
        handler.flush()

    logged = path.read_text()
    assert "9876543210" not in logged
    assert "INR 30,140.50" not in logged
    assert "[REDACTED]" in logged
