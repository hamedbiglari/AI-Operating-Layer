"""Regression tests for the User.is_active model property."""

import pytest

from app.models.enums import UserStatus
from app.models.user import User


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        pytest.param(UserStatus.ACTIVE, True, id="active"),
        pytest.param(UserStatus.INVITED, False, id="invited"),
        pytest.param(UserStatus.SUSPENDED, False, id="suspended"),
        pytest.param(UserStatus.DEACTIVATED, False, id="deactivated"),
    ],
)
def test_is_active_reports_current_user_status(status: UserStatus, expected: bool) -> None:
    user = User(status=status)

    assert user.is_active is expected


def test_is_active_reflects_deactivation_on_the_same_user() -> None:
    user = User(status=UserStatus.ACTIVE)
    assert user.is_active is True

    user.status = UserStatus.DEACTIVATED

    assert user.is_active is False
