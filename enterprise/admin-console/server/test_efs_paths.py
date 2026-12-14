"""
Tests for EFS path handling of employee IDs (CodeQL py/path-injection).

Run with:
  cd enterprise/admin-console/server
  python test_efs_paths.py
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import s3ops


class TestEfsEmployeeDir(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)
        self._old = s3ops.EFS_ROOT
        s3ops.EFS_ROOT = self.root

    def tearDown(self):
        s3ops.EFS_ROOT = self._old
        self.tmp.cleanup()

    def test_valid_ids(self):
        for emp_id in ("emp-carol", "emp-john_doe-1a2b", "emp-E001"):
            self.assertEqual(s3ops.efs_employee_dir(emp_id), os.path.join(self.root, emp_id))

    def test_rejects_traversal_and_malformed(self):
        for emp_id in ("..", ".", "", None, "emp-a/../..", "emp-..", "../emp-a", "emp-a/b", "carol", "emp-a\x00"):
            self.assertIsNone(s3ops.efs_employee_dir(emp_id), emp_id)

    def test_rejects_symlink_escape(self):
        outside = tempfile.mkdtemp()
        try:
            os.symlink(outside, os.path.join(self.root, "emp-link"))
            self.assertIsNone(s3ops.efs_employee_dir("emp-link"))
        finally:
            os.rmdir(outside)


class TestWorkspaceFilesRoute(unittest.TestCase):
    def test_dotdot_emp_id_rejected(self):
        os.environ.setdefault("JWT_SECRET", "test-secret")
        import auth as authmod
        import main
        from fastapi.testclient import TestClient
        token = authmod.create_token({"id": "emp-mgr", "role": "manager"})
        r = TestClient(main.app).get(
            "/api/v1/workspace/%2E%2E/files?agent_type=always-on",
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(r.status_code, 400)


if __name__ == "__main__":
    unittest.main()
