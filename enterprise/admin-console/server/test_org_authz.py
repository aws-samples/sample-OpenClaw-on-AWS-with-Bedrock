"""
Tests that organization write endpoints are admin-only.

An employee-role JWT must not be able to create an employee record (for example
one with role=admin and a chosen passwordHash) or create/modify a position.

Run with:
  cd enterprise/admin-console/server
  python test_org_authz.py
"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("JWT_SECRET", "test-secret")

import auth as authmod
import db
import main
from fastapi.testclient import TestClient


def _hdr(role):
    return {"Authorization": "Bearer " + authmod.create_token({"id": f"emp-{role}", "role": role})}


class TestOrgWritesRequireAdmin(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)
        self.created = []
        patches = [
            mock.patch.object(db, "create_employee", side_effect=lambda d: (self.created.append(dict(d)) or d)),
            mock.patch.object(db, "create_position", side_effect=lambda d: d),
            mock.patch.object(db, "update_position", side_effect=lambda i, d: d),
            mock.patch.object(db, "get_employees", return_value=[]),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_employee_cannot_create_admin(self):
        r = self.client.post("/api/v1/org/employees", headers=_hdr("employee"),
                             json={"id": "emp-evil", "name": "x", "role": "admin",
                                   "passwordHash": "$2b$12$abc", "mustChangePassword": False})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.created, [])

    def test_manager_cannot_create_employee(self):
        r = self.client.post("/api/v1/org/employees", headers=_hdr("manager"), json={"id": "emp-x", "name": "x"})
        self.assertEqual(r.status_code, 403)

    def test_admin_create_drops_password_hash(self):
        r = self.client.post("/api/v1/org/employees", headers=_hdr("admin"),
                             json={"id": "emp-new", "name": "New", "passwordHash": "$2b$12$abc"})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("passwordHash", self.created[0])
        self.assertTrue(self.created[0]["mustChangePassword"])

    def test_employee_cannot_write_positions(self):
        self.assertEqual(self.client.post("/api/v1/org/positions", headers=_hdr("employee"),
                                          json={"name": "p"}).status_code, 403)
        self.assertEqual(self.client.put("/api/v1/org/positions/pos-1", headers=_hdr("employee"),
                                         json={"toolAllowlist": ["shell"]}).status_code, 403)

    def test_admin_can_write_positions(self):
        self.assertEqual(self.client.post("/api/v1/org/positions", headers=_hdr("admin"),
                                          json={"name": "p"}).status_code, 200)


if __name__ == "__main__":
    unittest.main()
