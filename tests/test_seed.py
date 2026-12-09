"""Sample data: users of every role, their data and pipeline runs."""
import io
import unittest
from contextlib import redirect_stdout
from datetime import date

import db
from models import User
from scripts import seed
from tests.helpers import DBTestCase


class SeedTests(DBTestCase):
    def test_seed_all_creates_each_role_with_data(self):
        result = seed.seed_all(self.conn, users_per_role=3, today=date(2026, 12, 6), password="Test1234")
        self.assertEqual(result["users"], 6)
        self.assertEqual(result["pipeline_runs"], 6)
        self.assertEqual(db.count_users(self.conn, "member"), 3)
        self.assertEqual(db.count_users(self.conn, "admin"), 3)
        member = User.from_row(db.get_user_by_username(self.conn, "member01"))
        self.assertTrue(member.check_password("Test1234"))
        self.assertEqual(member.role, "member")
        counts = db.table_counts(self.conn)
        self.assertGreater(counts["transactions"], 20 * 6)
        self.assertEqual(counts["pipeline_stage_logs"], 6 * 6)

    def test_people_names_are_unique_and_made_up(self):
        names = seed.sample_people(20)
        self.assertEqual(len(set(names)), 20)
        self.assertTrue(all(" " in name for name in names))

    def test_seed_user_data_is_repeatable_and_per_user(self):
        first = seed.seed_user_data(self.conn, self.user_id, today=date(2026, 12, 6))
        again = seed.seed_user_data(self.conn, self.user_id, today=date(2026, 12, 6))
        self.assertEqual(first, again)              # replaces, does not add
        self.assertEqual(db.get_budgets(self.conn, self.user_id)["Overall"], 14000)

    def test_command_line(self):
        out = io.StringIO()
        with redirect_stdout(out):
            seed.main(["--db", self.db_path, "--users", "1"])
        self.assertIn("member01 / admin01", out.getvalue())


if __name__ == "__main__":
    unittest.main()
