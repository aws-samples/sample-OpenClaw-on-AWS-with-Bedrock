"""
Tests that monitor routes only return what the caller's role may see.

Sessions (list and detail): an employee sees only their own, a manager only
their department tree, an admin all. The other monitor read routes need the
admin or manager role, and a manager only gets their department's rows.

Run with:
  cd enterprise/admin-console/server
  python test_monitor_ownership.py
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
from routers import audit as audit_router
from routers import monitor as monitor_router

DEPARTMENTS = [
    {"id": "dept-eng"}, {"id": "dept-eng-sub", "parentId": "dept-eng"},
    {"id": "dept-sales"}, {"id": "dept-hq"},
]
# employee id -> department
DEPT_OF = {
    "emp-alice": "dept-eng", "emp-bob": "dept-eng", "emp-dave": "dept-eng-sub",
    "emp-carol": "dept-sales", "emp-admin": "dept-hq",
}
EMPLOYEES = [{"id": e, "name": e, "departmentId": d, "agentId": f"agent-{e}"} for e, d in DEPT_OF.items()]
AGENTS = [{"id": f"agent-{e}", "name": f"agent-{e}", "employeeId": e} for e in DEPT_OF]
AGENTS.append({"id": "agent-shared", "name": "agent-shared"})
SESSIONS = {f"sess-{e}": {"id": f"sess-{e}", "employeeId": e, "agentId": f"agent-{e}", "turns": 1}
            for e in DEPT_OF}
SESSIONS["sess-orphan"] = {"id": "sess-orphan"}  # no owner recorded
LATER = "9999-12-31T00:00:00+00:00"  # always inside the event stream's time window
AUDIT = [{"timestamp": LATER, "eventType": "agent_invocation", "actorId": a} for a in (*DEPT_OF, "system")]
ENG_TREE = ["emp-alice", "emp-bob", "emp-dave"]


def _hdr(emp_id, role, dept):
    return {"Authorization": "Bearer " + authmod.create_token(
        {"id": emp_id, "role": role, "departmentId": dept})}


ALICE = _hdr("emp-alice", "employee", "dept-eng")
MANAGER = _hdr("emp-mgr", "manager", "dept-eng")
ADMIN = _hdr("emp-admin", "admin", "dept-hq")

READ_ROUTES = (
    "/api/v1/monitor/system-status",
    "/api/v1/monitor/action-items",
    "/api/v1/monitor/events",
    "/api/v1/monitor/runtime-events",
    "/api/v1/monitor/agent-activity",
    "/api/v1/monitor/alerts",
    "/api/v1/monitor/health",
    "/api/v1/monitor/sessions/sess-emp-alice/takeover",
)


class TestMonitorOwnership(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)
        patches = [
            mock.patch.object(db, "get_departments", return_value=DEPARTMENTS),
            mock.patch.object(db, "get_employees", side_effect=lambda: [dict(e) for e in EMPLOYEES]),
            mock.patch.object(db, "get_agents", side_effect=lambda: [dict(a) for a in AGENTS]),
            mock.patch.object(db, "get_sessions", side_effect=lambda: [dict(s) for s in SESSIONS.values()]),
            mock.patch.object(db, "get_session", side_effect=lambda i: dict(SESSIONS[i]) if i in SESSIONS else None),
            mock.patch.object(db, "get_session_conversation",
                              side_effect=lambda i: [{"role": "user", "content": f"private text of {i}"}]),
            mock.patch.object(db, "get_audit_entries", side_effect=lambda **k: [dict(e) for e in AUDIT]),
            mock.patch.object(monitor_router, "usage_budgets", return_value=[]),
            mock.patch.object(monitor_router, "_get_agent_usage_recent", return_value={}),
            mock.patch.object(audit_router, "_calculate_agent_quality", return_value={"score": None}),
            mock.patch.dict(monitor_router._system_status_cache, {"data": {"gateway": "healthy"}}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def _detail(self, emp, hdr):
        return self.client.get(f"/api/v1/monitor/sessions/sess-{emp}", headers=hdr)

    def _listed(self, hdr):
        r = self.client.get("/api/v1/monitor/sessions", headers=hdr)
        self.assertEqual(r.status_code, 200)
        return sorted(s["employeeId"] for s in r.json())

    def test_employee_cannot_read_other_employees_sessions(self):
        # same department, another department, an admin's session, a session with no owner
        for other in ("emp-bob", "emp-carol", "emp-admin", "orphan"):
            with self.subTest(session=other):
                r = self._detail(other, ALICE)
                self.assertEqual(r.status_code, 403)
                self.assertNotIn("private text", r.text)
        self.assertEqual(self._listed(ALICE), ["emp-alice"])

    def test_employee_can_read_own_session(self):
        r = self._detail("emp-alice", ALICE)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["conversation"][0]["content"], "private text of sess-emp-alice")

    def test_manager_sees_only_their_department_tree(self):
        for emp, want in (("emp-alice", 200), ("emp-bob", 200), ("emp-dave", 200),
                          ("emp-carol", 403), ("emp-admin", 403), ("orphan", 403)):
            with self.subTest(session=emp):
                self.assertEqual(self._detail(emp, MANAGER).status_code, want)
        self.assertEqual(self._listed(MANAGER), ENG_TREE)

    def test_admin_sees_all_sessions(self):
        for emp in (*DEPT_OF, "orphan"):
            with self.subTest(session=emp):
                self.assertEqual(self._detail(emp, ADMIN).status_code, 200)
        self.assertEqual(self._listed(ADMIN), sorted(DEPT_OF))

    def test_unknown_session_is_404(self):
        for role, hdr in (("employee", ALICE), ("manager", MANAGER), ("admin", ADMIN)):
            with self.subTest(role=role):
                self.assertEqual(self._detail("nobody", hdr).status_code, 404)

    def test_other_read_routes_need_admin_or_manager(self):
        for role, hdr, want in (("employee", ALICE, 403), ("manager", MANAGER, 200), ("admin", ADMIN, 200)):
            for route in READ_ROUTES:
                with self.subTest(role=role, route=route):
                    self.assertEqual(self.client.get(route, headers=hdr).status_code, want)

    def test_manager_gets_only_department_rows(self):
        c = self.client
        events = c.get("/api/v1/monitor/events", headers=MANAGER).json()["events"]
        self.assertEqual(sorted(e["actorId"] for e in events), [*ENG_TREE, "system"])
        activity = c.get("/api/v1/monitor/agent-activity", headers=MANAGER).json()
        health = c.get("/api/v1/monitor/health", headers=MANAGER).json()
        want = sorted([*(f"agent-{e}" for e in ENG_TREE), "agent-shared"])
        self.assertEqual(sorted(a["id"] for a in activity["offline"]), want)
        self.assertEqual(sorted(a["agentId"] for a in health["agents"]), want)
        self.assertEqual(health["system"]["totalAgents"], len(want))
        takeover = "/api/v1/monitor/sessions/sess-{}/takeover".format
        self.assertEqual(c.get(takeover("emp-bob"), headers=MANAGER).status_code, 200)
        self.assertEqual(c.get(takeover("emp-carol"), headers=MANAGER).status_code, 403)

    def test_admin_gets_all_rows(self):
        c = self.client
        self.assertEqual(len(c.get("/api/v1/monitor/events", headers=ADMIN).json()["events"]), len(AUDIT))
        self.assertEqual(c.get("/api/v1/monitor/agent-activity", headers=ADMIN).json()["summary"]["total"], len(AGENTS))
        self.assertEqual(len(c.get("/api/v1/monitor/health", headers=ADMIN).json()["agents"]), len(AGENTS))

    def test_takeover_writes_stay_admin_only(self):
        c = self.client
        base = "/api/v1/monitor/sessions/sess-emp-alice"
        for role, hdr in (("employee", ALICE), ("manager", MANAGER)):
            with self.subTest(role=role):
                self.assertEqual(c.post(f"{base}/takeover", headers=hdr).status_code, 403)
                self.assertEqual(c.delete(f"{base}/takeover", headers=hdr).status_code, 403)
                self.assertEqual(c.post(f"{base}/send", headers=hdr, json={"message": "x"}).status_code, 403)
                self.assertEqual(c.post("/api/v1/admin/refresh-all", headers=hdr).status_code, 403)


if __name__ == "__main__":
    unittest.main(verbosity=2)
