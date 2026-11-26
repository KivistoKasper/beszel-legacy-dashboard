import importlib.util
from pathlib import Path
import unittest

APP_PATH = Path(__file__).resolve().parents[1] / "app.py"
spec = importlib.util.spec_from_file_location("wallboard_app", APP_PATH)
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)


class ContainerNormalisationTests(unittest.TestCase):
    def test_running_healthy(self):
        row = app._normalise_container({"id": "abc", "name": "nginx", "status": "Up 2 hours", "health": 2, "cpu": 3.2, "memory": 1048576})
        self.assertEqual(row["state"], "running")
        self.assertEqual(row["health"], "healthy")
        self.assertEqual(row["memory_bytes"], 1048576)

    def test_unhealthy_overrides_running(self):
        row = app._normalise_container({"name": "db", "status": "Up 1 hour", "health": 3})
        self.assertEqual(row["state"], "unhealthy")

    def test_exited(self):
        row = app._normalise_container({"name": "worker", "status": "Exited (1) 3 minutes ago", "health": 0})
        self.assertEqual(row["state"], "stopped")


if __name__ == "__main__":
    unittest.main()
