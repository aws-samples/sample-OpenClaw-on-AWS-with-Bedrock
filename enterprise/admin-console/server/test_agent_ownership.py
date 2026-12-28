"""
Tests that an employee can only reach their own agent's data.

An employee-role JWT must get 403 when it reads another employee's memory,
SOUL, export or workspace file versions, and must not be able to create
agents or bindings or read agent and routing metadata. Admin and manager
access is unchanged.

Run with:
  cd enterprise/admin-console/server
  python test_agent_ownership.py
"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("JWT_SECRET", "test-secret")

from fastapi.testclient import TestClient

import auth as authmod
import db
import main
import s3ops
from routers import bindings as bindings_router

AGENTS = {
    "agent-alice": {"id": "agent-alice", "employeeId": "emp-alice", "positionId": "pos-1"},
    "agent-bob": {"id": "agent-bob", "employeeId": "emp-bob", "positionId": "pos-1"},
}
BOB_KEY = "emp-bob/workspace/MEMORY.md"
ALICE_KEY = "emp-alice/workspace/MEMORY.md"


def _hdr(emp_id, role):
    return {"Authorization": "Bearer " + authmod.create_token({"id": emp_id, "role": role})}


ALICE = _hdr("emp-alice", "employee")


def _bob_reads(c, hdr):
    return {
        "memory": c.get("/api/v1/agents/agent-bob/memory", headers=hdr),
        "memory/date": c.get("/api/v1/agents/agent-bob/memory/2026-12-20", headers=hdr),
        "soul": c.get("/api/v1/agents/agent-bob/soul", headers=hdr),
        "soul/full": c.get("/api/v1/agents/agent-bob/soul/full", headers=hdr),
        "export": c.get("/api/v1/export/agent/agent-bob", headers=hdr),
        "tree": c.get("/api/v1/workspace/tree", params={"agent_id": "agent-bob"}, headers=hdr),
        "versions": c.get("/api/v1/workspace/file/versions", params={"key": BOB_KEY}, headers=hdr),
        "version": c.get("/api/v1/workspace/file/version", params={"key": BOB_KEY, "versionId": "v1"}, headers=hdr),
    }


class TestAgentOwnership(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)
        self.writes = []
        w = self.writes
        patches = [
            mock.patch.object(db, "get_agent", side_effect=lambda i: dict(AGENTS[i]) if i in AGENTS else None),
            mock.patch.object(db, "get_employees", return_value=[]),
            mock.patch.object(db, "get_positions", return_value=[{"id": "pos-1", "name": "P"}]),
            mock.patch.object(db, "create_agent", side_effect=lambda d: w.append("agent") or d),
            mock.patch.object(db, "provision_employee_atomic", side_effect=lambda **k: w.append("provision") or True),
            mock.patch.object(db, "create_binding", side_effect=lambda d: w.append("binding") or d),
            mock.patch.object(db, "create_position", side_effect=lambda d: d),
            mock.patch.object(db, "get_routing_rules", return_value=[]),
            mock.patch.object(db, "get_bindings", return_value=[
                {"employeeId": "emp-bob", "mode": "1:1", "agentId": "agent-bob"}]),
            mock.patch.object(bindings_router, "_write_user_mapping", side_effect=lambda *a: w.append("mapping")),
            mock.patch.object(s3ops, "get_agent_memory", return_value={"memoryMd": "m"}),
            mock.patch.object(s3ops, "get_daily_memory", return_value="m"),
            mock.patch.object(s3ops, "get_soul_layers", return_value={"personal": "s"}),
            mock.patch.object(s3ops, "get_workspace_tree", return_value={"personal": []}),
            mock.patch.object(s3ops, "list_versions", return_value=[{"versionId": "v1"}]),
            mock.patch.object(s3ops, "read_version", return_value="old"),
            mock.patch.object(s3ops, "read_file", return_value="f"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_employee_cannot_read_other_employees_agent_data(self):
        for name, r in _bob_reads(self.client, ALICE).items():
            with self.subTest(route=name):
                self.assertEqual(r.status_code, 403)

    def test_employee_can_read_own_agent_data(self):
        c = self.client
        self.assertEqual(c.get("/api/v1/agents/agent-alice/memory/2026-12-20", headers=ALICE).status_code, 200)
        self.assertEqual(c.get("/api/v1/agents/agent-alice/soul/full", headers=ALICE).status_code, 200)
        self.assertEqual(c.get("/api/v1/export/agent/agent-alice", headers=ALICE).status_code, 200)
        self.assertEqual(c.get("/api/v1/workspace/file/version",
                               params={"key": ALICE_KEY, "versionId": "v1"}, headers=ALICE).status_code, 200)

    def test_admin_and_manager_can_read_any_agent(self):
        for hdr in (_hdr("emp-admin", "admin"), _hdr("emp-mgr", "manager")):
            for name, r in _bob_reads(self.client, hdr).items():
                with self.subTest(route=name):
                    self.assertEqual(r.status_code, 200)

    def test_employee_cannot_create_agents_or_bindings(self):
        c = self.client
        self.assertEqual(c.post("/api/v1/agents", headers=ALICE,
                                json={"id": "agent-bob", "employeeId": "emp-bob", "positionId": "pos-1"}).status_code, 403)
        self.assertEqual(c.post("/api/v1/bindings", headers=ALICE,
                                json={"employeeId": "emp-bob", "channel": "slack", "channelUserId": "U1"}).status_code, 403)
        self.assertEqual(c.post("/api/v1/bindings/provision-by-position", headers=ALICE,
                                json={"positionId": "pos-1"}).status_code, 403)
        self.assertEqual(self.writes, [])

    def test_admin_can_create_agent_and_binding(self):
        admin = _hdr("emp-admin", "admin")
        self.assertEqual(self.client.post("/api/v1/agents", headers=admin, json={"id": "agent-x"}).status_code, 200)
        self.assertEqual(self.client.post("/api/v1/bindings", headers=admin,
                                          json={"employeeId": "emp-bob", "channel": "slack", "channelUserId": "U1"}).status_code, 200)

    def test_agent_and_routing_metadata_need_admin_or_manager(self):
        c = self.client
        calls = {
            "agent": lambda h: c.get("/api/v1/agents/agent-bob", headers=h),
            "routing/rules": lambda h: c.get("/api/v1/routing/rules", headers=h),
            "routing/resolve": lambda h: c.get("/api/v1/routing/resolve",
                                               params={"channel": "slack", "user_id": "emp-bob"}, headers=h),
        }
        cases = (("employee", ALICE, 403),
                 ("admin", _hdr("emp-admin", "admin"), 200),
                 ("manager", _hdr("emp-mgr", "manager"), 200))
        for role, hdr, want in cases:
            for name, call in calls.items():
                with self.subTest(role=role, route=name):
                    self.assertEqual(call(hdr).status_code, want)


if __name__ == "__main__":
    unittest.main()
