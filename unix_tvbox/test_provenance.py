import unittest

from . import dex_contract as dc
from . import provenance as p
from .sources import Source


def source(api="csp_Test", **kw):
    return Source("L01-S001", "sites", dict(name="测试", api=api, type=3, **kw), "1" * 64)


class TestContract(unittest.TestCase):
    def test_owner_and_override(self):
        index = dc.inspect(
            b"""  Class descriptor  : 'Lcom/github/catvod/spider/Child;'
  Superclass        : 'Lcom/github/catvod/spider/Base;'
      name          : 'homeContent'
      access        : 0x0001 (PUBLIC)
  Class descriptor  : 'Lcom/github/catvod/spider/Base;'
  Superclass        : 'Lcom/github/catvod/crawler/Spider;'
      name          : 'homeContent'
      access        : 0x0101 (PUBLIC NATIVE)
      name          : 'playerContent'
      access        : 0x0101 (PUBLIC NATIVE)
      name          : 'searchContent'
  virtual call Landroid/webkit/WebView;.loadUrl
  Class descriptor  : 'Lcom/github/catvod/crawler/Spider;'
      name          : 'init'
""".splitlines()
        )
        c = dc.contract(index, "csp_Child")
        self.assertEqual(c["inherited"], ["playerContent", "searchContent"])
        self.assertEqual(c["declared"], ["homeContent"])
        self.assertEqual(c["native"], ["playerContent"])
        self.assertTrue(c["web"])
        self.assertNotEqual(c["schema"], dc.contract(index, "csp_Base")["schema"])
        self.assertFalse(dc.contract(index, "csp_Missing")["found"])

    def test_cycle_and_no_code_in_name(self):
        node = dc.ENTRY + "A;"
        idx = {node: dict(parent=node, own=set(), native=set(), web=False, library=False)}
        self.assertEqual(dc.contract(idx, "csp_A")["levels"], 1)
        with self.assertRaises(ValueError):
            dc.contract(idx, "csp_A?token")
        with self.assertRaises(ValueError):
            p._words(["arbitrary"])

    def test_roles_and_privacy(self):
        self.assertEqual(p._host("https://site.example.org/path"), "https://site.example.org/")
        for target in (
            "https://site.example.org/xyz?key=123",
            "https://bad:secret@example.org/",
            "http://127.0.0.1/",
            "https://localhost/",
            "https://site.example.org/?id=12",
        ):
            self.assertEqual(p._host(target), "")
        self.assertEqual(p.trace(source("csp_Bili"), set(), [])[0], "仅知平台")
        self.assertEqual(p.trace(source(), {"DEX_REFERENCES"}, [])[0], "其他代码引用")
        self.assertEqual(p.trace(source(), {"EXT"}, ["https://site.example.org/"])[0], "配置明示")
        self.assertEqual(p.trace(source(), {"EXTERNAL_BASE"}, ["https://site.example.org/"])[0], "外置规则")
        with self.assertRaises(ValueError):
            p.trace(source(), {"RESTRICTED"}, ["https://site.example.org/"])
        site = source("csp_HBOttLiveCAT", ext="https://example.org/tv.m3u")
        self.assertEqual(p.trace(site, set(), [])[0], "直播清单")
        site.id = "L07-S043"
        self.assertEqual(p._js(site), [])


if __name__ == "__main__":
    unittest.main()
