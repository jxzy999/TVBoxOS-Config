import unittest

from . import embed


class TestFrame(unittest.TestCase):
    def test_player_shape_and_ambiguity(self):
        valid = embed._PLAYER + "/index.php/play/70.html"

        def page(url, other=""):
            return (
                f'<div class="embed-responsive"><iframe {other} allowfullscreen src="{url}"></iframe></div>'
            )

        self.assertEqual(embed.address(page(valid + "?")), valid)
        for uri in (
            valid + "?auth=1",
            valid + "#foo",
            valid.replace("https", "http"),
            valid.replace(".com/", ".com.x/"),
            "file:///usr",
            "//127.0.0.1",
        ):
            self.assertIsNone(embed.address(page(uri)))
        self.assertIsNone(embed.address(page(valid) + page(valid)))
        self.assertIsNone(embed.address(page(valid, 'srcdoc="x"')))
        self.assertIsNone(embed.address(page(valid).replace("embed-responsive", "advert")))

    def test_issued_choices_only(self):
        u = embed._PAGE + "archives/7/"
        links = [
            "?action=get&p=1",
            u + "?action=get&p=2",
            "https://evil.example/x",
            "/archives/9/?action=get&p=7",
            "?action=get&p=1&extra=3",
            "?action=get&p=1",
        ]
        doc = (
            '<div class="card-body button-list">'
            + "".join(f'<a href="{h}">link</a>' for h in links)
            + "</div>"
        )
        self.assertEqual(embed.episodes(u, doc), [u + links[0], links[1]])
        self.assertFalse(embed.episodes("https://example.org/archives/7/", doc))
        with self.assertRaises(ValueError):
            embed.probe(dict(base={}), None)
