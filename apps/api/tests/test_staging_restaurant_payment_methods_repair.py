import pytest

from migrations.staging_restaurant_payment_methods_repair import (
    CHECK_NAME,
    INDEX_NAME,
    REPAIR_CONFIRMATION,
    TABLE_NAME,
    UNIQUE_NAME,
    _payment_methods_table,
    _assert_staging_target,
)


def test_repair_definition_matches_0027_without_later_notification_column():
    _, table, index = _payment_methods_table()

    assert [column.name for column in table.columns] == [
        "id",
        "client_id",
        "method",
        "display_name",
        "instructions",
        "account_name",
        "account_number",
        "qr_image_url",
        "receipt_required",
        "is_active",
        "created_at",
        "updated_at",
    ]
    assert "notification_email" not in table.c
    assert index.name == INDEX_NAME
    assert list(index.columns.keys()) == ["client_id"]
    assert {constraint.name for constraint in table.constraints} >= {
        UNIQUE_NAME,
        CHECK_NAME,
    }
    assert any(
        foreign_key.target_fullname == "clients.id"
        and foreign_key.ondelete == "CASCADE"
        for foreign_key in table.foreign_keys
    )


def test_repair_requires_explicit_staging_identity(monkeypatch):
    monkeypatch.delenv("AYV_STAGING_REPAIR_CONFIRMATION", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "staging")
    monkeypatch.setenv("AYV_STAGING_DB", "openlivery_staging")
    monkeypatch.setenv("AYV_STAGING_USER", "openlivery_staging")

    with pytest.raises(RuntimeError, match="staging repair is disabled"):
        _assert_staging_target(object())


def test_repair_confirmation_constant_is_not_implicit():
    assert REPAIR_CONFIRMATION == "RECREATE_RESTAURANT_PAYMENT_METHODS_STAGING"
    assert TABLE_NAME == "restaurant_payment_methods"
