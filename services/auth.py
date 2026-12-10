"""Sign-up and sign-in logic shared by the web pages and the REST API.

Syllabus topics: FUNCTIONS, EXCEPTIONS, OOP (returns User objects)
"""
import db
from errors import AuthError, DuplicateUserError
from models import User
from validation import validate_registration


def register(conn, form, role="member"):
    """Create an account. Returns (user, errors); user is None when errors is not empty."""
    clean, errors = validate_registration(form)
    if errors:
        return None, errors
    try:
        user_id = db.add_user(conn, clean["username"], clean["full_name"],
                              User.hash_password(clean["password"]), role=role)
    except DuplicateUserError as exc:
        return None, {"username": str(exc)}
    return load_user(conn, user_id), {}


def authenticate(conn, username, password):
    """Return the User for a correct username + password, else raise AuthError.

    The same message is used for "no such user" and "wrong password" so the
    form does not reveal which usernames exist.
    """
    user = User.from_row(db.get_user_by_username(conn, username))
    if user is None or not user.check_password(password):
        raise AuthError("Wrong username or password.")
    if not user.is_active:
        raise AuthError("This account is disabled. Ask an administrator to enable it.")
    return user


def load_user(conn, user_id):
    return User.from_row(db.get_user(conn, user_id)) if user_id else None
