import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
try:
    from cka.ui import ExamApp
except ImportError:
    ExamApp=None
from cka import session

@unittest.skipIf(ExamApp is None,"Textual not installed")
class UITests(unittest.IsolatedAsyncioTestCase):
    async def test_navigation_flags_and_hint(self):
        with tempfile.TemporaryDirectory() as d, patch.object(session,"STATE",Path(d)), patch.object(session,"DB",Path(d)/"test.db"):
            sid=session.create(42,"study",None)
            app=ExamApp(sid)
            async with app.run_test(size=(110,36)) as pilot:
                await pilot.pause()
                self.assertEqual(app.index,0)
                await pilot.press("f","d","n","h")
                await pilot.pause()
                self.assertEqual(app.index,1)
                self.assertEqual(session.read(sid)["progress"]["Q01"],{"flag":True,"done":True})
                self.assertIn("Solution:",str(app.query_one("#detail").content))
                await pilot.press("p","q")
