"""User accounts: a base ``User`` class with ``Member`` and ``Admin`` subclasses.

Syllabus topics: CLASSES, CONSTRUCTORS, INSTANCE VARIABLES, ACCESS MODIFIERS,
INHERITANCE, POLYMORPHISM, SETS
The password hash is stored in a name-mangled ``__password_hash`` attribute so
code outside the class cannot read it by accident (``user.__password_hash``
raises AttributeError). It is only used through ``check_password()``.
"""
from werkzeug.security import check_password_hash, generate_password_hash


class User:
    """Someone who can sign in. Subclasses decide what each role may do."""

    role = "user"

    def __init__(self, user_id, username, full_name, password_hash, active=True, created_at=None):
        self.id = user_id
        self.username = username
        self.full_name = full_name
        self._active = bool(active)             # _protected: subclasses may read it
        self.__password_hash = password_hash    # __private: only this class uses it
        self.created_at = created_at

    # ----- behaviour shared by every role ----------------------------------
    @property
    def is_active(self):
        return self._active

    def check_password(self, password):
        """True when ``password`` matches the stored hash."""
        if not self.__password_hash or not password:
            return False
        return check_password_hash(self.__password_hash, password)

    @staticmethod
    def hash_password(password):
        return generate_password_hash(password)

    def display_name(self):
        return self.full_name or self.username

    def to_dict(self):
        """Public fields only: the password hash never leaves the object."""
        return {
            "id": self.id,
            "username": self.username,
            "full_name": self.full_name,
            "role": self.role,
            "active": self.is_active,
            "created_at": self.created_at,
        }

    # ----- behaviour each role overrides (polymorphism) ----------------------
    def permissions(self):
        """Set of permission names. Subclasses add to it."""
        return {"manage_own_budget"}

    def can(self, permission):
        return permission in self.permissions()

    def role_label(self):
        return "User"

    # ----- factory -----------------------------------------------------------
    @classmethod
    def from_row(cls, row):
        """Build the right subclass (Member or Admin) from a database row."""
        if row is None:
            return None
        data = dict(row)
        user_class = ROLE_CLASSES.get(data.get("role"), Member)
        return user_class(data["id"], data["username"], data.get("full_name", ""),
                          data.get("password_hash"), data.get("active", 1), data.get("created_at"))

    def __repr__(self):
        return f"<{type(self).__name__} {self.username!r}>"


class Member(User):
    """A regular user who tracks their own money."""

    role = "member"

    def role_label(self):
        return "Member"


class Admin(User):
    """Staff account: everything a member can do, plus user management."""

    role = "admin"

    def permissions(self):
        # Extend the parent's set instead of repeating it.
        return super().permissions() | {"manage_users", "view_all_pipeline_runs"}

    def role_label(self):
        return "Administrator"


# Lookup table: role name stored in the database -> class to instantiate.
ROLE_CLASSES = {"member": Member, "admin": Admin}
