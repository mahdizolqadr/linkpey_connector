"""Pure template tests: also runnable without Odoo (python3 -m unittest tests/test_template.py)."""
import unittest

try:
    from ..tools import template as tpl
except (ImportError, ValueError):  # run on its own
    import importlib.util
    import pathlib

    _spec = importlib.util.spec_from_file_location(
        "tpl", pathlib.Path(__file__).resolve().parent.parent / "tools" / "template.py")
    tpl = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(tpl)


class TestTemplate(unittest.TestCase):
    def test_empty_line_dropped(self):
        text = tpl.render("🛍 {name}\n\n💰 {price}\n\n🛒 {link}", {"name": "کفش", "price": "", "link": "https://x/p"})
        self.assertEqual(text, "🛍 کفش\n\n🛒 https://x/p")

    def test_unknown_placeholder_kept(self):
        self.assertEqual(tpl.render("{name} {unknown}", {"name": "a"}), "a {unknown}")

    def test_fit_keeps_link(self):
        values = {"name": "t", "content": "متن طولانی " * 1000, "link": "https://x/p/1"}
        for images, limit in ((0, 4000), (1, 1500), (3, 1000)):
            text = tpl.render("{name}\n\n{content}\n\n{link}", values, images)
            self.assertLessEqual(len(text), limit)
            self.assertTrue(text.endswith("https://x/p/1"))

    def test_hashtags(self):
        self.assertEqual(tpl.hashtags(["هوش مصنوعی", "AI & ML", ""]), "#هوش_مصنوعی #AI_ML")


if __name__ == "__main__":
    unittest.main()
