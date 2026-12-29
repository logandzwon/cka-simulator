import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from cka import imagecache as c

class ImageCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = Path(self.tmp.name) / "cache" / "images"
        self.patch = patch.object(c, "CACHE", self.cache)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def fixture(self, image):
        self.cache.mkdir(parents=True, exist_ok=True)
        tar, meta = c.cache_paths(image)
        tar.write_bytes(b"fixture archive")
        meta.write_text(json.dumps({"image": c.canonical(image), "platform": c.PLATFORM,
                                    "bytes": tar.stat().st_size, "sha256": c.sha256(tar)}))
        return tar

    def test_canonical_and_integrity(self):
        self.assertEqual(c.canonical("nginx:1.27-alpine"), "docker.io/library/nginx:1.27-alpine")
        self.assertEqual(c.canonical("calico/node:v3.33.0"), "docker.io/calico/node:v3.33.0")
        image = "registry.k8s.io/pause:3.10.2"
        tar = self.fixture(image)
        self.assertEqual(c.valid_archive(image), tar)
        tar.write_bytes(b"corrupted data!")
        self.assertIsNone(c.valid_archive(image))

    def test_hit_imports_without_pulling(self):
        image = "registry.k8s.io/pause:3.10.2"
        tar = self.fixture(image)
        nodes = {n: set() for n in c.lab.NODES}
        with patch.object(c, "load_nodes", return_value=nodes), patch.object(c, "pull") as pull,              patch.object(c, "import_image") as imp:
            c.ensure_images({image: ("a-worker", "b-worker")})
            pull.assert_not_called()
            self.assertEqual(imp.call_count, 2)
            imp.assert_any_call("a-worker", image, tar)

    def test_existing_guest_populates_without_upstream(self):
        image = "docker.io/library/nginx:1.27-alpine"
        nodes = {n: set() for n in c.lab.NODES}
        nodes["b-worker"].add(image)
        with patch.object(c, "load_nodes", return_value=nodes), patch.object(c, "pull") as pull,              patch.object(c, "export_image", return_value=Path("archive")) as export,              patch.object(c, "import_image") as imp:
            c.ensure_images({image: ("a-cp", "b-cp")}, populate_only=True)
            pull.assert_not_called()
            export.assert_called_once_with("b-worker", image)
            imp.assert_not_called()

    def test_cold_cache_pulls_once(self):
        image = "registry.k8s.io/pause:3.10.2"
        nodes = {n: set() for n in c.lab.NODES}
        with patch.object(c, "load_nodes", return_value=nodes), patch.object(c, "pull") as pull,              patch.object(c, "export_image", return_value=Path("archive")) as export,              patch.object(c, "import_image") as imp:
            c.ensure_images({image: c.lab.NODES})
            pull.assert_called_once_with("a-cp", image)
            export.assert_called_once_with("a-cp", image)
            self.assertEqual(imp.call_count, 3)

    def test_clear_only_cache(self):
        tar = self.fixture("registry.k8s.io/pause:3.10.2")
        state = Path(self.tmp.name)/"history.sqlite3"
        state.write_bytes(b"history")
        c.clear()
        self.assertFalse(tar.exists())
        self.assertEqual(state.read_bytes(), b"history")

    def test_extract(self):
        self.assertEqual(list(c.extract_images({"spec":{"containers":[{"image":"calico/node:v3.33.0"}]}})),
                         ["docker.io/calico/node:v3.33.0"])
