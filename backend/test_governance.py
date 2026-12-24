"""Access control and AI guardrail checks, through the HTTP API.
Run with `python test_governance.py [part of a test name]...` (or pytest).
In-memory database, no network."""

import json
import os
import sys
import time

os.environ["BUSINESS_HUB_DB_PATH"] = ":memory:"

import duckdb
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

import access
import ai_generator
import db
import main

access.SCRYPT["n"] = 2  # fast hashes; the real cost is only slowness

PASSWORD = "correct horse"
TABLES = {
    "bronze_people": ("bronze", "SELECT * FROM (VALUES (1, 'ana@x.com', 'BR', 10.5, '7'), (2, 'bob@y.com', 'US', 99.0, 'secretval')) t(id, email, country, salary, code)"),
    "silver_sales": ("silver", "SELECT * FROM (VALUES ('BR', 5), ('US', 7)) t(country, amount)"),
    "gold_totals": ("gold", "SELECT 12 AS total"),
}


def fresh(setup=True) -> TestClient:
    """A new database with three datasets and, unless told otherwise, a signed-in admin."""
    db._conn = duckdb.connect(":memory:")
    db._init_schema(db._conn)
    for table, (layer, sql) in TABLES.items():
        db._conn.execute(f"CREATE TABLE {table} AS {sql}")
        db._conn.execute("INSERT INTO _datasets (id, name, table_name, layer, row_count) VALUES (?, ?, ?, ?, 2)", [table, table, table, layer])
    db._conn.execute("INSERT INTO _integrations (id, name, type, config) VALUES ('i1', 'crm', 'postgresql', '{\"password\": \"hunter2\"}')")
    client = TestClient(main.app)
    if setup:
        ok(client.post("/api/auth/setup", json={"username": "root", "password": PASSWORD}))
    return client


def ok(response, status=200):
    assert response.status_code == status, (response.status_code, response.text)
    return response.json()


def signed_in(admin, username, role_id) -> TestClient:
    ok(admin.post("/api/iam/users", json={"username": username, "role_id": role_id, "password": PASSWORD}))
    client = TestClient(main.app)
    ok(client.post("/api/auth/login", json={"username": username, "password": PASSWORD}))
    return client


def user_id(admin, username):
    return next(u["id"] for u in ok(admin.get("/api/iam/users")) if u["username"] == username)


def rule(admin, subject_type, subject_id, scope, access, status=200, **extra):
    return ok(admin.put("/api/iam/rules", json={"subject_type": subject_type, "subject_id": subject_id, "scope": scope, "access": access, **extra}), status)


def query(client, sql, status=200):
    return ok(client.post("/api/query", json={"sql": sql}), status)


def test_open_until_first_admin_then_locked():
    client = fresh(setup=False)
    assert len(ok(client.get("/api/datasets"))) == 3
    assert ok(client.get("/api/auth/me"))["access_control"] is False
    ok(client.post("/api/iam/users", json={"username": "x", "role_id": "admin", "password": PASSWORD}), 409)
    ok(client.post("/api/auth/setup", json={"username": "root", "password": "short"}), 400)
    ok(client.post("/api/auth/setup", json={"username": "root", "password": PASSWORD}, headers={"Sec-Fetch-Site": "cross-site"}), 403)
    ok(client.post("/api/auth/setup", json={"username": "root", "password": PASSWORD}))
    ok(client.post("/api/auth/setup", json={"username": "eve", "password": PASSWORD}), 409)


def test_default_users():
    admin = fresh(setup=False)
    ok(admin.post("/api/auth/setup/defaults", headers={"Sec-Fetch-Site": "cross-site"}), 403)
    ok(admin.post("/api/auth/setup/defaults"))
    ok(admin.post("/api/auth/setup/defaults"), 409)
    flagged = lambda: {u["username"] for u in ok(admin.get("/api/iam/users")) if u["default_password"]}
    clients = {}
    for username, _, password, role in access.DEFAULT_USERS:
        clients[username] = TestClient(main.app)
        ok(clients[username].post("/api/auth/login", json={"username": username, "password": password}))
        assert ok(clients[username].get("/api/auth/me"))["user"]["role_name"].lower() == role
    assert flagged() == {"admin", "engineer", "analyst", "viewer"}
    ok(clients["viewer"].get("/api/iam/users"), 403)

    ok(clients["analyst"].post("/api/auth/password", json={"current_password": "hub-analyst", "new_password": PASSWORD}))
    ok(admin.put(f"/api/iam/users/{user_id(admin, 'viewer')}", json={"role_id": "viewer", "password": PASSWORD}))
    ok(admin.put(f"/api/iam/users/{user_id(admin, 'engineer')}", json={"role_id": "engineer", "display_name": "Eve"}))
    assert flagged() == {"admin", "engineer"}

    ok(fresh().post("/api/auth/setup/defaults"), 409)  # an own admin exists: no known-password accounts appear


def test_every_api_route_needs_a_session():
    fresh()
    stranger = TestClient(main.app)
    public = {"/api/health", "/api/auth/me", "/api/auth/setup", "/api/auth/setup/defaults", "/api/auth/login", "/api/auth/logout", "/api/ingest/webhook/{pipeline_id}"}
    checked = 0
    for route in main.app.routes:
        if isinstance(route, APIRoute) and route.path.startswith("/api/") and route.path not in public:
            for method in route.methods:
                response = stranger.request(method, route.path)
                # 422: the body was refused before auth ran; check the dependency instead.
                if response.status_code == 422:
                    def calls(d):
                        return {d.call} | {c for sub in d.dependencies for c in calls(sub)}
                    assert access.current_user in calls(route.dependant), route.path
                else:
                    assert response.status_code == 401, (method, route.path, response.status_code)
                checked += 1
    assert checked > 50, checked


def test_role_permissions():
    admin = fresh()
    viewer = signed_in(admin, "vera", "viewer")
    for method, path in [("GET", "/api/pipelines"), ("GET", "/api/transforms"), ("GET", "/api/integrations"), ("GET", "/api/saved-queries"),
                         ("GET", "/api/ai/settings"), ("GET", "/api/iam/users"), ("GET", "/api/iam/audit"), ("POST", "/api/seed/reset")]:
        ok(viewer.request(method, path), 403)
    ok(viewer.post("/api/query", json={"sql": "SELECT 1"}), 403)
    ok(viewer.post("/api/dashboards", json={"name": "x"}), 403)
    ok(viewer.get("/api/dashboards"))

    role = ok(admin.post("/api/iam/roles", json={"name": "Plumber", "permissions": ["pipelines.manage"]}))["id"]
    plumber = signed_in(admin, "pam", role)
    assert ok(plumber.get("/api/integrations"))[0]["config"] == {}
    assert ok(admin.get("/api/integrations"))[0]["config"] == {"password": "hunter2"}


def test_dataset_rules_most_specific_wins():
    admin = fresh()
    ana = signed_in(admin, "ana", "analyst")
    uid = user_id(admin, "ana")
    names = lambda: {d["table_name"] for d in ok(ana.get("/api/datasets"))}
    assert names() == {"silver_sales", "gold_totals"}
    query(ana, "SELECT * FROM bronze_people", 400)
    ok(ana.get("/api/datasets/bronze_people/preview"), 404)
    ok(ana.get("/api/datasets/bronze_people/schema"), 404)

    rule(admin, "role", "analyst", "gold_totals", "none")
    assert names() == {"silver_sales"}
    rule(admin, "user", uid, "*", "read")  # everything, but the role's table rule is more specific
    assert names() == {"silver_sales", "bronze_people"}
    rule(admin, "user", uid, "gold_totals", "read")
    assert names() == set(TABLES)
    ok(admin.delete(f"/api/iam/rules/user/{uid}/*"))
    assert names() == {"silver_sales", "gold_totals"}
    decided = {d["scope"]: d["effective"] for d in ok(admin.get(f"/api/iam/access/user/{uid}"))["datasets"]}
    assert decided["bronze_people"] is None and decided["gold_totals"]["subject_type"] == "user"


def test_masks_and_row_filters_cannot_be_escaped():
    admin = fresh()
    ana = signed_in(admin, "ana", "analyst")
    uid = user_id(admin, "ana")
    rule(admin, "user", uid, "bronze_people", "read", 400, row_filter="nope = 1")
    rule(admin, "user", uid, "bronze_people", "read", 400, row_filter="1=1) UNION SELECT * FROM _users --")
    rule(admin, "user", uid, "layer:bronze", "read", 400, row_filter="country = 'BR'")
    rule(admin, "user", uid, "bronze_people", "write", 400, masked_columns=["email"])
    rule(admin, "user", uid, "bronze_people", "read", masked_columns=["EMAIL", "salary"], row_filter="country = 'BR' OR country = 'PT'")

    assert query(ana, "SELECT * FROM bronze_people")["rows"] == [[1, "***", "BR", None, "7"]]
    assert ok(ana.get("/api/datasets/bronze_people/preview"))["rows"] == [[1, "***", "BR", None, "7"]]
    assert query(ana, "SELECT p.email, SUM(p.salary) FROM main.bronze_people p GROUP BY 1")["rows"] == [["***", None]]
    assert query(ana, "SELECT bronze_people.id FROM bronze_people JOIN silver_sales USING (country)")["rows"] == [[1]]

    # The failing CASTs sit on filtered-out rows, so they must not run. DuckDB
    # only reorders filters like this on larger tables.
    db._conn.execute("CREATE TABLE bronze_big AS SELECT i, CASE WHEN i % 2 = 0 THEN '1' ELSE 'secret' || i END code FROM range(1000000) r(i)")
    rule(admin, "user", uid, "bronze_big", "read", row_filter="i % 2 = 0")
    assert query(ana, "SELECT count(*) FROM bronze_big WHERE CAST(code AS INT) > 0")["rows"] == [[500000]]

    for sql in [
        "SELECT p FROM bronze_people p", "SELECT * FROM (FROM bronze_people)", "SELECT * FROM \"BRONZE_PEOPLE\"",
        "WITH bronze_people AS (SELECT * FROM bronze_people) SELECT * FROM bronze_people",
        "WITH _restricted_bronze_people AS (SELECT * FROM bronze_people) SELECT * FROM bronze_people",
        "SELECT (SELECT max(email) FROM bronze_people)", "SELECT id, email FROM silver_sales FULL JOIN bronze_people USING (country)",
        "SELECT email FROM bronze_people UNION SELECT email FROM bronze_people",
        "SELECT * FROM silver_sales, LATERAL query('SELECT * FROM bronze_people')", "SELECT * FROM silver_sales, LATERAL query_table('_users')",
        "SELECT * FROM silver_sales, LATERAL duckdb_tables()", "SELECT * FROM silver_sales, LATERAL read_text('main.py')",
        "SELECT * FROM _users", "SELECT * FROM main._sessions", "SELECT * FROM information_schema.tables",
    ]:
        try:
            text = ana.post("/api/query", json={"sql": sql}).text
        except duckdb.Error:  # invalid SQL surfaces as a 500 in the real server
            continue
        assert not any(s in text for s in ("ana@x.com", "bob@y.com", "secretval", "99.0", "password_hash", "import")), (sql, text)


def test_transforms_cannot_launder_data():
    admin = fresh()
    eve = signed_in(admin, "eve", "engineer")
    uid = user_id(admin, "eve")
    body = {"name": "t", "sql_text": "SELECT email FROM bronze_people", "target_layer": "gold", "target_table": "gold_copy"}
    tid = ok(eve.post("/api/transforms", json=body))["id"]
    ok(eve.post(f"/api/transforms/{tid}/run"))
    ok(eve.post("/api/transforms", json={**body, "target_table": "_users"}), 400)
    ok(eve.post("/api/pipelines", json={"name": "p", "integration_id": "i1", "source_config": {}, "target_table": "_users"}), 400)

    rule(admin, "user", uid, "bronze_people", "read", masked_columns=["email"])
    ok(eve.post("/api/transforms", json=body), 403)
    ok(eve.put(f"/api/transforms/{tid}", json=body), 403)
    ok(eve.post(f"/api/transforms/{tid}/run"), 403)
    assert ok(eve.post("/api/transforms/preview", json={"sql": body["sql_text"]}))["rows"] == [["***"], ["***"]]
    ok(eve.delete("/api/datasets/bronze_people"), 403)
    ok(eve.post("/api/pipelines", json={"name": "p", "integration_id": "i1", "source_config": {}, "target_table": "Bronze_People"}), 403)

    pid = ok(admin.post("/api/pipelines", json={"name": "p", "integration_id": "i1", "source_config": {}, "target_table": "bronze_people"}))["id"]
    ok(eve.put(f"/api/pipelines/{pid}", json={"name": "p", "integration_id": "i1", "source_config": {}, "target_table": "bronze_mine"}), 403)
    for method, path in [("POST", "/run"), ("POST", "/start-stream"), ("POST", "/stop-stream"), ("DELETE", "")]:
        ok(eve.request(method, f"/api/pipelines/{pid}{path}"), 403)


def test_dashboard_widgets_follow_the_viewer():
    admin = fresh()
    did = ok(admin.post("/api/dashboards", json={"name": "People"}))["id"]
    for sql in ("SELECT email FROM bronze_people", "SELECT total FROM gold_totals"):
        qid = ok(admin.post("/api/saved-queries", json={"name": sql, "sql_text": sql}))["id"]
        ok(admin.post(f"/api/dashboards/{did}/widgets", json={"title": sql, "widget_type": "table", "saved_query_id": qid}))
    viewer = signed_in(admin, "vera", "viewer")
    blocked, allowed = ok(viewer.get(f"/api/dashboards/{did}/data"))["widgets"]
    assert blocked["data"] is None and "not allowed" in blocked["error"]
    assert allowed["data"]["rows"] == [[12]]


def test_sessions_and_the_last_admin():
    admin = fresh()
    ana = signed_in(admin, "ana", "analyst")
    uid, root = user_id(admin, "ana"), user_id(admin, "root")
    ok(admin.delete(f"/api/iam/users/{root}"), 409)
    ok(admin.put(f"/api/iam/users/{root}", json={"role_id": "viewer"}), 409)
    ok(admin.put(f"/api/iam/users/{root}", json={"role_id": "admin", "active": False}), 409)
    ok(admin.delete("/api/iam/roles/admin"), 409)
    ok(admin.delete("/api/iam/roles/analyst"), 409)

    ok(ana.post("/api/auth/password", json={"current_password": "wrong one", "new_password": "another pass"}), 400)
    ok(ana.post("/api/auth/password", json={"current_password": PASSWORD, "new_password": "another pass"}))
    ok(ana.get("/api/datasets"))
    ok(admin.put(f"/api/iam/users/{uid}", json={"role_id": "analyst", "active": False}))
    ok(ana.get("/api/datasets"), 401)
    ok(ana.post("/api/auth/login", json={"username": "ana", "password": "another pass"}), 401)
    ok(admin.post("/api/auth/logout"))
    ok(admin.get("/api/datasets"), 401)
    for _ in range(10):
        ok(admin.post("/api/auth/login", json={"username": "root", "password": "guess"}), 401)
    ok(admin.post("/api/auth/login", json={"username": "root", "password": PASSWORD}), 429)


def test_audit_log():
    admin = fresh()
    ana = signed_in(admin, "ana", "analyst")
    query(ana, "SELECT total FROM gold_totals")
    ok(ana.get("/api/iam/users"), 403)
    ok(admin.delete("/api/datasets/gold_totals"))
    entries = {(e["username"], e["action"]): e for e in ok(admin.get("/api/iam/audit"))}
    assert entries["ana", "queries.execute_query"]["detail"] == "SELECT total FROM gold_totals"
    assert entries["ana", "iam.list_users"]["outcome"] == "denied"
    assert entries["root", "datasets.delete_dataset"]["detail"] == "gold_totals"
    assert "as Analyst" in entries["root", "iam.create_user"]["detail"]
    assert PASSWORD not in json.dumps(ok(admin.get("/api/iam/audit")))


class FakeProvider:
    """Answers with a plan and remembers everything it was sent."""

    def __init__(self, sql):
        self.sql, self.seen = sql, []

    def generate_json(self, system, messages, schema):
        self.seen.append(json.dumps(messages))
        plan = {"summary": "", "silver": [{"name": "s", "target_table": "silver_new", "sql": self.sql}], "gold": [],
                "dashboard": {"name": "AI dash", "widgets": [{"title": "w", "type": "table", "sql": "SELECT * FROM silver_new"}]}}
        return json.dumps(plan), {"role": "assistant", "content": ""}


def ask_ai(client, sql, tables=("bronze_people",), status=200, **extra):
    provider = FakeProvider(sql)
    original, ai_generator.build_provider = ai_generator.build_provider, lambda settings: provider
    try:
        return ok(client.post("/api/ai/plan", json={"tables": list(tables), **extra}), status), "\n".join(provider.seen)
    finally:
        ai_generator.build_provider = original


def policy(admin, **changes):
    ok(admin.put("/api/iam/ai-policy", json={**ok(admin.get("/api/iam/ai-policy")), **changes}))


def test_ai_only_sees_what_policy_allows():
    admin = fresh()
    result, sent = ask_ai(admin, "SELECT id, country FROM bronze_people", goal="mail ceo@corp.com about it")
    assert not result["validation"]["errors"]
    assert "BR" in sent and "secretval" in sent
    assert not any(s in sent for s in ("ana@x.com", "10.5", "99.0", "ceo@corp.com"))
    applied = ok(admin.post("/api/ai/apply", json={"plan": result["plan"]}))
    assert applied["tables"] == ["silver_new"] and applied["widgets_created"] == 1

    # Failed CASTs quote the offending value; it must not reach the model.
    policy(admin, datasets={"bronze_people": "schema"})
    result, sent = ask_ai(fresh_table(admin), "SELECT CAST(code AS INT) AS code FROM bronze_people")
    assert result["validation"]["errors"] and "Could not convert" in sent
    assert "secretval" not in sent and "sample_rows" not in sent

    policy(admin, datasets={"bronze_people": "blocked"})
    ask_ai(admin, "SELECT 1", status=400)
    result, sent = ask_ai(admin, "SELECT * FROM bronze_people", tables=["silver_sales"])
    assert "not allowed" in result["validation"]["errors"][0]
    assert "bronze_people" not in json.loads(sent.splitlines()[0])[0]["content"]
    ok(admin.post("/api/ai/apply", json={"plan": result["plan"]}), 400)


def fresh_table(admin):
    db._conn.execute("DROP TABLE silver_new")
    return admin


def test_ai_limits():
    admin = fresh()
    ana, eve = signed_in(admin, "ana", "analyst"), signed_in(admin, "eve", "engineer")
    ask_ai(ana, "SELECT 1", status=403)
    ok(eve.put("/api/ai/settings", json={"provider": "anthropic", "model": "m"}), 403)
    ok(eve.post("/api/ai/test", json={}), 403)
    policy(admin, daily_limit=1)
    result, _ = ask_ai(eve, "SELECT id FROM bronze_people")
    ask_ai(eve, "SELECT id FROM bronze_people", status=403)
    rule(admin, "user", user_id(admin, "eve"), "layer:silver", "read")
    ok(eve.post("/api/ai/apply", json={"plan": result["plan"]}), 403)
    rule(admin, "user", user_id(admin, "eve"), "bronze_people", "read", masked_columns=["email"])
    policy(admin, daily_limit=0)
    ask_ai(eve, "SELECT id FROM bronze_people", status=400)
    policy(admin, enabled=False)
    ask_ai(admin, "SELECT id FROM bronze_people", status=403)

    policy(admin, enabled=True, local_only=True)
    ok(admin.post("/api/ai/test", json={}), 403)
    for settings in ({"preset": "ollama", "model": "gpt-oss:20b-cloud"}, {"preset": "ollama", "model": "llama3.1", "base_url": "https://evil.example/v1"}):
        ok(admin.post("/api/ai/test", json={"settings": {"provider": "openai_compatible", **settings}}), 403)
    ok(admin.post("/api/ai/test", json={"settings": {"provider": "openai_compatible", "preset": "custom", "model": "x", "base_url": "http://127.0.0.1:9/v1"}}), 502)


def test_frontend_route_serves_only_the_frontend():
    client = fresh()
    if not main._FRONTEND_DIST.exists():
        return
    root = main._FRONTEND_DIST.parent.parent
    for path in ("/..%2f..%2frun.py", "/%2e%2e/%2e%2e/run.py", f"/{root.as_posix()}/run.py"):
        assert "Business Hub launcher" not in client.get(path).text, path


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_") and (not sys.argv[1:] or any(part in name for part in sys.argv[1:])):
            started = time.monotonic()
            test()
            print(f"ok  {name} ({time.monotonic() - started:.1f}s)")
