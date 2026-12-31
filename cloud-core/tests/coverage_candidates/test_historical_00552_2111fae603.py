import pytest
from pydantic import ValidationError

from app.schemas.user import UserSelfUpdate


def test_user_self_update_accepts_omitted_email():
    update = UserSelfUpdate(name="Updated name")

    assert update.email is None
    assert update.name == "Updated name"


def test_user_self_update_accepts_explicit_null_email():
    update = UserSelfUpdate(email=None)

    assert update.email is None


@pytest.mark.parametrize("email", ["person@example.com", "", "not-an-email"])
def test_user_self_update_rejects_any_direct_email_change(email):
    with pytest.raises(ValidationError, match="sign-in email changes only after confirmation"):
        UserSelfUpdate(email=email)
