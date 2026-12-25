import gzip
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).parent))
import littleakiba_scraper as scraper


class ReleaseRangeTests(unittest.TestCase):
    def test_selects_both_release_boundaries_and_everything_between(self):
        source = """
        <ul>
          <li><a href="/tcg/weiss-schwarz/browse/723">Cards</a><p>Azur Lane Vol.3</p></li>
          <li><a href="/tcg/weiss-schwarz/browse/721">Cards</a><p>Chou Kaguya-hime! Premium</p></li>
          <li><a href="/tcg/weiss-schwarz/browse/667">Cards</a><p>Make Heroine ga Oosuguru!</p></li>
          <li class="disabled"><p>Older release</p></li>
        </ul>
        """
        releases = scraper.browse_releases(source)
        self.assertEqual(
            scraper.releases_in_range(releases),
            [
                ("Azur Lane Vol.3", "/tcg/weiss-schwarz/browse/723"),
                ("Chou Kaguya-hime! Premium", "/tcg/weiss-schwarz/browse/721"),
                ("Make Heroine ga Oosuguru!", "/tcg/weiss-schwarz/browse/667"),
            ],
        )

    def test_missing_boundary_fails_instead_of_widening_scope(self):
        with self.assertRaisesRegex(ValueError, "expected exactly one release"):
            scraper.releases_in_range([("Azur Lane Vol.3", "/browse/723")])

    def test_accepts_site_spelling_of_make_heroine_title(self):
        releases = [
            ("Azur Lane Vol.3", "/browse/723"),
            ("Make Heroine ga Oosugiru!", "/browse/667"),
        ]
        self.assertEqual(scraper.releases_in_range(releases), releases)


class CardPageTests(unittest.TestCase):
    def test_extracts_card_fields_and_translated_effect(self):
        source = """
        <div class="card_details">
          <div class="image"><a class="fullview" href="https://images.littleakiba.com/tcg/card100693-large.webp">
            <img class="thumbnail" src="https://images.littleakiba.com/tcg/card100693-medium.webp">
          </a></div>
          <div class="details">
            <h4>自慢の俊足 檸檬<br>Proud Speed Lemon</h4>
            <small>MKI/W126-001 RR</small>
            <ul>
              <li><label>Type</label><span>:</span>Character</li>
              <li><label>Color</label><span>:</span>Yellow</li>
              <li><label>Level</label><span>:</span>0</li>
              <li><label>Cost</label><span>:</span>0</li>
              <li><label>Trigger</label><span>:</span>0</li>
              <li><label>Power</label><span>:</span>1500</li>
              <li><label>Soul</label><span>:</span>1</li>
              <li><label>Traits</label><div class="la-traitlist">Youth 《青春》<br>Makeine 《マケイン》</div></li>
            </ul>
            <p><label>Card Text/Abilities:</label></p>
            <p>【A】When this card is placed on stage, you may pay the cost.<br>Choose a character.</p>
            <p>【自】日本語の効果</p>
          </div>
        </div>
        """
        card = scraper.parse_card_page(source, "Make Heroine ga Oosuguru!")
        self.assertEqual(card["code"], "MKI/W126-001")
        self.assertEqual(card["set"], "Make Heroine ga Oosuguru! (W126)")
        self.assertEqual(card["name"], "Proud Speed Lemon")
        self.assertEqual(card["traits"], ["Youth", "Makeine"])
        self.assertEqual(card["eff"], "[AUTO]When this card is placed on stage, you may pay the cost.\nChoose a character.")
        self.assertEqual(card["laImg"], "https://images.littleakiba.com/tcg/card100693-large.webp")
        self.assertEqual(card["trig"], [])
        self.assertFalse(card["has"])

    def test_rejects_card_without_required_metadata(self):
        with self.assertRaisesRegex(ValueError, "missing its card_details"):
            scraper.parse_card_page("<html><body></body></html>", "Series")

    def test_defaults_missing_numeric_stats_and_trigger_fields(self):
        source = """
        <div class="card_details">
          <div class="image"><a class="fullview" href="https://images.littleakiba.com/tcg/card100001-large.webp"></a></div>
          <div class="details">
            <h4>Test Character</h4>
            <small>AZL/S139-001 RR</small>
            <ul>
              <li><label>Type</label>Character</li>
              <li><label>Color</label>Red</li>
            </ul>
            <p><label>Card Text/Abilities:</label></p>
          </div>
        </div>
        """
        card = scraper.parse_card_page(source, "Azur Lane Vol.3")
        self.assertEqual(card["lv"], 0)
        self.assertEqual(card["cost"], 0)
        self.assertEqual(card["pw"], 0)
        self.assertEqual(card["soul"], 0)
        self.assertEqual(card["trig"], [])


class CatalogMergeTests(unittest.TestCase):
    def test_deduplicates_by_code_and_set(self):
        cards = [
            {"code": "IMS/SE55-02", "set": "Million Live! (SE55)", "name": "First"},
            {"code": "IMS/SE55-02", "set": "Million Live! (SE55)", "name": "Duplicate"},
            {"code": "IMS/SE55-03", "set": "Million Live! (SE55)", "name": "Different card"},
        ]
        unique, duplicate_count = scraper.deduplicate_cards(cards)
        self.assertEqual(duplicate_count, 1)
        self.assertEqual([card["name"] for card in unique], ["First", "Different card"])

    def test_merges_new_cards_without_losing_existing_collection_fields(self):
        existing = [
            {
                "code": "A/W01-001",
                "set": "Series (W01)",
                "series": "Series",
                "eff": "Old effect",
                "laImg": "",
                "has": True,
                "sh": 134,
                "pos": 2,
                "own": 3,
            }
        ]
        scraped = [
            {
                "code": "A/W01-001",
                "set": "Series (W01)",
                "series": "Series",
                "type": "Character",
                "name": "Existing card",
                "col": "Yellow",
                "lv": 0,
                "cost": 0,
                "pw": 1500,
                "soul": 1,
                "traits": [],
                "trig": [],
                "eff": "New effect",
                "laImg": "https://images.littleakiba.com/tcg/card1-large.webp",
            },
            {
                "code": "B/W02-001",
                "set": "Series (W02)",
                "series": "Series",
                "type": "Character",
                "name": "New card",
                "col": "Blue",
                "lv": 0,
                "cost": 0,
                "pw": 1500,
                "soul": 1,
                "traits": [],
                "trig": [],
                "eff": "New card",
                "laImg": "https://images.littleakiba.com/tcg/card2-large.webp",
            },
        ]
        merged, added, updated = scraper.merge_cards(existing, scraped)
        self.assertEqual((added, updated), (1, 1))
        self.assertEqual(merged[0]["eff"], "New effect")
        self.assertEqual(merged[0]["own"], 3)
        self.assertEqual(merged[0]["sh"], 134)
        self.assertEqual(merged[1]["code"], "B/W02-001")

    def test_rejects_partial_scrape_records(self):
        with self.assertRaisesRegex(ValueError, "scraped card is missing fields"):
            scraper.merge_cards([], [{"code": "A/W01-001", "set": "Series"}])

    def test_embedded_catalog_round_trip_preserves_html_around_data(self):
        cards = [{"code": "A/01", "set": "Test", "has": False}]
        encoded = scraper.base64.b64encode(
            gzip.compress(json.dumps(cards).encode("utf-8"), mtime=0)
        )
        source = scraper.DATA_OPEN + encoded + scraper.DATA_CLOSE
        decoded, before, after = scraper.embedded_catalog(source)
        self.assertEqual(decoded, cards)
        self.assertTrue(before.endswith(scraper.DATA_OPEN))
        self.assertEqual(after, scraper.DATA_CLOSE)

    def test_apply_updates_compressed_catalog_and_preserves_surrounding_html(self):
        initial = [{"code": "OLD/01-001", "set": "Old", "has": False}]
        encoded = scraper.base64.b64encode(
            gzip.compress(json.dumps(initial).encode("utf-8"), mtime=0)
        )
        scraped = [
            {
                "code": "NEW/02-001",
                "series": "New",
                "set": "New (02)",
                "type": "Character",
                "name": "New Card",
                "col": "Blue",
                "lv": 0,
                "cost": 0,
                "pw": 1500,
                "soul": 1,
                "traits": [],
                "trig": [],
                "eff": "[AUTO] A test effect.",
                "laImg": "https://images.littleakiba.com/tcg/card2-large.webp",
            }
        ]
        with tempfile.TemporaryDirectory() as directory:
            index = Path(directory) / "index.html"
            index.write_bytes(b"<main>" + scraper.DATA_OPEN + encoded + scraper.DATA_CLOSE + b"</main>")
            self.assertEqual(scraper.apply_to_index(index, scraped), (1, 0))
            updated_html = index.read_bytes()
            updated, before, after = scraper.embedded_catalog(updated_html)
        self.assertEqual(before, b"<main>" + scraper.DATA_OPEN)
        self.assertEqual(after, scraper.DATA_CLOSE + b"</main>")
        self.assertEqual([card["code"] for card in updated], ["OLD/01-001", "NEW/02-001"])


if __name__ == "__main__":
    unittest.main()
