from io import BytesIO
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
import unittest
from unittest.mock import patch
from urllib.request import ProxyHandler, build_opener

from PIL import Image
from PIL.PngImagePlugin import PngInfo
import uvicorn

from auth import OwnerAuth
from dashboard import ROOT, create_app, data_directory, initialize_owner
from owner_profile import MOOD_OPTIONS, ProfileStore
from plan import PersonalPlan
from todos import PersonalTodoStore


class StarterTests(unittest.TestCase):
    def test_setup_is_repeatable_and_preserves_existing_records(self):
        with TemporaryDirectory() as directory, patch.dict("os.environ", {"OPS_BASE_DATA_DIR": directory}):
            root = Path(directory)
            todos = PersonalTodoStore(root / "tasks.json")
            todos.create("An older task")
            plan = PersonalPlan(root / "plan.md")
            _, revision = plan.read()
            plan.save("# An older plan", revision)
            password = "local test password only"
            with patch("dashboard.getpass.getpass", side_effect=[password, password]):
                initialize_owner()
            with patch("dashboard.getpass.getpass", side_effect=AssertionError("setup unexpectedly prompted again")):
                initialize_owner()
            self.assertIsNotNone(OwnerAuth(root).login(password, "local"))
            self.assertEqual(PersonalTodoStore(root / "tasks.json").list()[0].title, "An older task")
            self.assertEqual(PersonalPlan(root / "plan.md").read()[0], "# An older plan")

    def test_session_is_revocable_and_unique_per_login(self):
        with TemporaryDirectory() as directory:
            owner = OwnerAuth(Path(directory))
            password = "local test password only"
            owner.initialize(password)
            first = owner.login(password, "local")
            second = owner.login(password, "local")
            self.assertIsNotNone(owner.session(first))
            self.assertIsNotNone(owner.session(second))
            self.assertNotEqual(owner.session(first), owner.session(second))
            owner.logout(first)
            self.assertIsNone(owner.session(first))
            self.assertIsNotNone(owner.session(second))
            self.assertIsNone(OwnerAuth(Path(directory)).session(second))

    def test_demo_uses_the_demo_directory(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            personal = root / "personal"
            demo = root / "demo"
            with patch.dict("os.environ", {"OPS_BASE_DATA_DIR": str(personal)}):
                create_app(demo, demo=True)
            self.assertFalse(personal.exists())
            self.assertFalse(OwnerAuth(demo).is_initialized)
            self.assertEqual(len(PersonalTodoStore(demo / "tasks.json").list()), 2)


    def test_demo_serves_each_page_over_loopback(self):
        with TemporaryDirectory() as directory, socket.create_server(("127.0.0.1", 0)) as listener:
            root = Path(directory)
            private = root / "private"
            with patch.dict("os.environ", {"OPS_BASE_DATA_DIR": str(private)}):
                app = create_app(root / "demo", demo=True)
                server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
                thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
                opener = build_opener(ProxyHandler({}))
                base_url = f"http://127.0.0.1:{listener.getsockname()[1]}"
                thread.start()
                try:
                    deadline = monotonic() + 10
                    while not server.started and thread.is_alive() and monotonic() < deadline:
                        sleep(0.05)
                    self.assertTrue(server.started, "The demo server did not start.")
                    for route, expected in (
                        ("/", "Outline a presentation"),
                        ("/profile", "Sample Owner"),
                        ("/diary", "Diary"),
                        ("/budget", "Example paycheck"),
                        ("/roadmap", "Long-Term Plan"),
                    ):
                        with self.subTest(route=route), opener.open(base_url + route, timeout=3) as response:
                            self.assertEqual(response.status, 200)
                            self.assertIn(expected, response.read().decode("utf-8"))
                    self.assertFalse(private.exists())
                finally:
                    server.should_exit = True
                    thread.join(timeout=5)
                    self.assertFalse(thread.is_alive(), "The test server did not stop.")

    def test_checkout_is_refused_as_a_data_directory(self):
        with self.assertRaises(ValueError):
            data_directory(ROOT / "private")

    def test_profile_persists_and_mood_expires(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "profile.sqlite3"
            profile = ProfileStore(path)
            with patch.object(ProfileStore, "_today", return_value="2027-02-08"):
                profile.update_preferences("Example owner", "dark", "blue")
                profile.set_mood(MOOD_OPTIONS[0][0])
                self.assertEqual(ProfileStore(path).get().mood, MOOD_OPTIONS[0][0])
            with patch.object(ProfileStore, "_today", return_value="2027-02-09"):
                reopened = ProfileStore(path).get()
                self.assertEqual((reopened.display_name, reopened.theme, reopened.accent), ("Example owner", "dark", "blue"))
                self.assertEqual(reopened.mood, "")

    def test_profile_photo_is_normalized_and_removable(self):
        with TemporaryDirectory() as directory, BytesIO() as raw:
            profile = ProfileStore(Path(directory) / "profile.sqlite3")
            metadata = PngInfo()
            metadata.add_text("Comment", "synthetic private metadata")
            with Image.new("RGB", (500, 250), "green") as image:
                image.save(raw, "PNG", pnginfo=metadata)
            self.assertRaises(ValueError, profile.set_avatar, "image/jpeg", raw.getvalue())
            profile.set_avatar("image/png", raw.getvalue())
            with Image.open(BytesIO(profile.read_avatar())) as avatar:
                self.assertLessEqual(max(avatar.size), 384)
                self.assertNotIn("Comment", avatar.info)
            profile.remove_avatar()
            self.assertIsNone(profile.read_avatar())
