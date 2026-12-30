"""Run with:  python -m unittest discover tests

WHY THIS FILE EXISTS: SOLUM has two databases (SQLite by default, PostgreSQL for heavy use) and one
server that talks to either. In v1.0.1 the server called functions the SQLite side didn't have, so a
fresh install could not create an agent key or save a thought. These tests fail if that happens again.
No server, no model download and no PostgreSQL are needed.
"""
import ast
import os
import sys
import tempfile
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
_tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ.update(SOLUM_DB_BACKEND="sqlite", SOLUM_DATA_DIR=_tmp.name)


def tree(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return ast.parse(f.read())


class BothBackendsMatchTheServer(unittest.TestCase):
    def test_every_call_fits_both_backends(self):
        calls = [n for n in ast.walk(tree("server.py")) if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)
                 and n.func.value.id in ("db", "auth", "agent_keys")]
        self.assertGreater(len(calls), 50)
        problems = []
        for backend in ("sqlite", "pg"):
            for module in ("db", "auth", "agent_keys"):
                funcs = {n.name: n.args for n in tree(f"{module}_{backend}.py").body if isinstance(n, ast.FunctionDef)}
                for c in (c for c in calls if c.func.value.id == module):
                    where = f"server.py:{c.lineno} {module}.{c.func.attr} on {backend}"
                    a = funcs.get(c.func.attr)
                    if a is None:
                        problems.append(where + ": missing")
                        continue
                    names = [x.arg for x in a.args]
                    extra = [k.arg for k in c.keywords if k.arg and k.arg not in names + [x.arg for x in a.kwonlyargs] and not a.kwarg]
                    if extra:
                        problems.append(f"{where}: does not accept {extra}")
                    if len(c.args) > len(names) and not a.vararg:
                        problems.append(where + ": too many arguments")
        self.assertEqual(problems, [], "\n" + "\n".join(problems))


    def test_server_has_no_database_specific_sql(self):
        """SQL that only one database understands belongs in db_pg.py / db_sqlite.py, never in server.py."""
        sql = [n.value for n in ast.walk(tree("server.py")) if isinstance(n, ast.Constant) and isinstance(n.value, str)
               and n.value.lstrip().upper().startswith(("SELECT ", "INSERT ", "UPDATE ", "DELETE FROM "))]
        self.assertEqual([q for q in sql if any(x in q for x in ("%s", " ? ", "::", "NOW()", "INTERVAL", "= ?"))], [])


class Sqlite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import agent_keys
        import db
        cls.db, cls.keys = db, agent_keys
        db.init_db()
        agent_keys.init_agent_keys_table()

    def vec(self, *head):
        return list(head) + [0.0] * (768 - len(head))

    def save(self, text, parent=None, vec=None):
        return self.db.store_thought(content=text, embedding=vec or self.vec(1.0), parent_id=parent)

    def test_agent_key_can_be_created_and_used(self):
        agent, error = self.keys.create_agent("laptop", can_read=True, can_write=True, notes="my notes")
        self.assertIsNone(error)
        self.assertEqual(agent["notes"], "my notes")
        self.assertEqual(self.keys.get_agent_by_key(agent["api_key"])["agent_name"], "laptop")

    def test_branches_do_not_use_top_level_numbers(self):
        star = self.save("star")
        a, b = self.save("one", star), self.save("two", star)
        self.assertEqual([self.db.get_display_id(x) for x in (star, a, b)], [str(star), f"{star}.a", f"{star}.b"])
        self.assertEqual(self.save("next star"), star + 1)
        self.assertEqual([c["preview"] for c in self.db.get_children(star)], ["one", "two"])

    def test_branch_of_a_branch_files_under_the_star(self):
        star = self.save("star")
        self.assertEqual(self.db.get_display_id(self.save("two", self.save("one", star))), f"{star}.b")

    def test_letters_and_numbers_are_never_reused(self):
        star = self.save("star")
        a, b = self.save("a", star), self.save("b", star)
        self.assertTrue(self.db.set_parent(a, None)[0])
        self.assertEqual(self.db.get_display_id(self.save("c", star)), f"{star}.c")
        last = self.save("temporary")
        self.db.delete_thought(last)
        self.assertEqual(self.save("after delete"), last + 1)

    def test_set_parent_refuses_loops_and_missing(self):
        star = self.save("star")
        branch = self.save("branch", star)
        for child, parent in ((star, star), (star, branch), (star, 999999), (999999, star)):
            self.assertFalse(self.db.set_parent(child, parent)[0], (child, parent))
        self.assertEqual(self.db.get_display_id(star), str(star))

    def test_related_band(self):
        star = self.save("related", vec=self.vec(0.0, 1.0))
        hits = self.db.find_cluster_candidates(self.vec(0.0, 0.8, 0.6))     # similarity 0.80
        self.assertEqual([h["id"] for h in hits], [star])
        self.assertAlmostEqual(hits[0]["similarity"], 0.8, places=3)
        self.assertEqual(self.db.find_cluster_candidates(self.vec(0.0, 1.0)), [])  # a duplicate, not "related"

    def test_edited_words_leave_keyword_search(self):
        tid = self.save("the xylophone is loud")
        self.db.update_thought(tid, content="the trumpet is loud")
        conn = self.db.get_db()
        find = lambda w: [r[0] for r in conn.execute("SELECT rowid FROM thoughts_fts WHERE thoughts_fts MATCH ?", (w,))]
        try:
            self.assertEqual((find("xylophone"), find("trumpet")), ([], [tid]))
        finally:
            conn.close()

    def test_history_filter(self):
        tid = self.save("first")
        self.db.update_thought(tid, content="second")
        self.assertEqual([h["action"] for h in self.db.get_thought_history(thought_id=tid)], ["update", "create"])
        self.assertEqual([h["action"] for h in self.db.get_thought_history(thought_id=tid, action="create")], ["create"])

    def test_demo_never_touches_real_memory(self):
        import start_demo
        with tempfile.TemporaryDirectory() as d:
            real = os.path.join(d, "data", "brain.db")
            os.makedirs(os.path.dirname(real))
            with open(real, "w") as f:
                f.write("real memory")
            start_demo.DEMO_DATA = os.path.join(d, "data", "demo")
            start_demo.prep_db()
            with open(real) as f:
                self.assertEqual(f.read(), "real memory")
            self.assertTrue(os.path.exists(os.path.join(d, "data", "demo", "brain.db")))
        self.assertNotEqual(os.path.join(ROOT, "data"), start_demo.DEMO_DATA)

    def test_two_agents_saving_at_once(self):
        star, ids, errors = self.save("busy star"), [], []

        def work():
            try:
                for _ in range(5):
                    ids.append(self.save("x", star))
            except Exception as e:  # noqa: BLE001
                errors.append(repr(e))
        threads = [threading.Thread(target=work) for _ in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(errors, [])
        self.assertEqual(len({self.db.get_display_id(i) for i in ids}), 30)


if __name__ == "__main__":
    unittest.main()
