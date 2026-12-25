#!/usr/bin/env python3
"""Refresh Weiss Schwarz cards from the inclusive Make Heroine--Azur Lane range."""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen


LISTING_URL = "https://littleakiba.com/tcg/weiss-schwarz/"
START_RELEASE = "Make Heroine ga Oosuguru!"
END_RELEASE = "Azur Lane Vol.3"
DATA_OPEN = b'<script type="application/json" id="data">'
DATA_CLOSE = b"</script>"
MAX_PAGE_BYTES = 8 * 1024 * 1024
IMAGE_PATTERN = re.compile(
    r"^https://images\.littleakiba\.com/tcg/card\d+-large\.(?:jpg|webp)$",
    re.IGNORECASE,
)
CARD_CODE_PATTERN = re.compile(r"^([A-Za-z0-9]+/[A-Za-z0-9]+-[A-Za-z0-9]+)")
CARD_LINK_PATTERN = re.compile(r"/tcg/weiss-schwarz/card/(\d+)/?$")
TRIGGER_NAMES = (
    "Soul",
    "Door",
    "Gate",
    "Book",
    "Wind",
    "Treasure",
    "Choice",
    "Standby",
    "Shot",
    "Return",
    "Stock",
)


class Element:
    def __init__(self, tag: str, attrs: dict[str, str | None]) -> None:
        self.tag = tag
        self.attrs = attrs
        self.children: list[Element | str] = []

    def find_all(self, tag: str | None = None, class_name: str | None = None) -> list[Element]:
        found: list[Element] = []
        for child in self.children:
            if not isinstance(child, Element):
                continue
            classes = child.attrs.get("class", "").split()
            if (tag is None or child.tag == tag) and (class_name is None or class_name in classes):
                found.append(child)
            found.extend(child.find_all(tag, class_name))
        return found

    def find(self, tag: str | None = None, class_name: str | None = None) -> Element | None:
        found = self.find_all(tag, class_name)
        return found[0] if found else None

    def text(self) -> str:
        parts: list[str] = []
        for child in self.children:
            if isinstance(child, str):
                parts.append(child)
            elif child.tag == "br":
                parts.append("\n")
            else:
                parts.append(child.text())
        return "".join(parts)


class DocumentParser(HTMLParser):
    VOID_TAGS = {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Element("document", {})
        self.stack = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = Element(tag, dict(attrs))
        self.stack[-1].children.append(node)
        if tag not in self.VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.stack[-1].children.append(Element(tag, dict(attrs)))

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data: str) -> None:
        self.stack[-1].children.append(data)


def parse_html(source: str) -> Element:
    parser = DocumentParser()
    parser.feed(source)
    parser.close()
    return parser.root


def clean_text(value: str) -> str:
    return re.sub(r"[ \t\f\v]+", " ", value).strip()


def browse_releases(source: str) -> list[tuple[str, str]]:
    root = parse_html(source)
    releases: list[tuple[str, str]] = []
    for item in root.find_all("li"):
        link = next(
            (
                node
                for node in item.find_all("a")
                if re.search(r"/tcg/weiss-schwarz/browse/\d+/?$", node.attrs.get("href") or "")
            ),
            None,
        )
        title = item.find("p")
        if link is None or title is None:
            continue
        releases.append((clean_text(title.text()), link.attrs["href"] or ""))
    return releases


def releases_in_range(
    releases: list[tuple[str, str]], start_title: str = START_RELEASE, end_title: str = END_RELEASE
) -> list[tuple[str, str]]:
    titles = [title.casefold() for title, _ in releases]
    start_aliases = {start_title.casefold()}
    if start_title.casefold() == "make heroine ga oosuguru!":
        start_aliases.add("make heroine ga oosugiru!")
    start = [i for i, title in enumerate(titles) if title in start_aliases]
    end = [i for i, title in enumerate(titles) if title == end_title.casefold()]
    if len(start) != 1:
        raise ValueError(f"expected exactly one release named {start_title!r}; found {len(start)}")
    if len(end) != 1:
        raise ValueError(f"expected exactly one release named {end_title!r}; found {len(end)}")
    lo, hi = sorted((start[0], end[0]))
    return releases[lo : hi + 1]


def card_ids_from_browse(source: str) -> list[str]:
    root = parse_html(source)
    ids: list[str] = []
    seen: set[str] = set()
    for link in root.find_all("a"):
        match = CARD_LINK_PATTERN.search(urlparse(link.attrs.get("href", "")).path)
        if match and match.group(1) not in seen:
            seen.add(match.group(1))
            ids.append(match.group(1))
    return ids


def series_from_browse(source: str) -> str:
    root = parse_html(source)
    translation = root.find("div", "translation")
    heading = translation.find("h2") if translation else None
    title = clean_text(heading.text()) if heading else ""
    if not title:
        raise ValueError("browse page is missing its series heading")
    return title


def labeled_values(details: Element) -> dict[str, tuple[str, Element]]:
    values: dict[str, tuple[str, Element]] = {}
    for item in details.find_all("li"):
        label = item.find("label")
        if label is None:
            continue
        name = clean_text(label.text()).rstrip(":").casefold()
        raw = item.text()
        value = re.sub(r"^\s*" + re.escape(label.text()) + r"\s*:?\s*", "", raw, count=1)
        values[name] = (clean_text(value), item)
    return values


def numeric_field(values: dict[str, tuple[str, Element]], name: str, code: str) -> int:
    if name.casefold() not in values:
        return 0
    value = values.get(name.casefold(), ("", None))[0]
    match = re.search(r"-?\d+", value)
    if match is None:
        raise ValueError(f"{code}: card page has no numeric {name} field")
    return int(match.group())


def parse_traits(item: Element | None) -> list[str]:
    if item is None:
        return []
    trait_list = item.find("div", "la-traitlist")
    raw = trait_list.text() if trait_list else item.text()
    names = [clean_text(name) for name in re.findall(r"([^《\n]+?)\s*《[^》]*》", raw)]
    if not names:
        names = [clean_text(line) for line in raw.splitlines() if re.search(r"[A-Za-z]", line)]
    return list(dict.fromkeys(name for name in names if name))


def parse_triggers(value: str) -> list[str]:
    value = value.casefold()
    if not value or value.strip(" 0-+×x") == "":
        return []
    return [name for name in TRIGGER_NAMES if re.search(r"\b" + name.casefold() + r"\b", value)]


def english_card_effect(details: Element) -> str:
    paragraphs = details.find_all("p")
    for index, paragraph in enumerate(paragraphs):
        labels = paragraph.find_all("label")
        if not any("card text/abilities" in clean_text(label.text()).casefold() for label in labels):
            continue
        for candidate in paragraphs[index + 1 :]:
            effect = clean_text(candidate.text()).replace("\r", "")
            if re.search(r"[A-Za-z]", effect):
                effect = re.sub(r"【\s*A\s*】", "[AUTO]", effect, flags=re.IGNORECASE)
                effect = re.sub(r"【\s*C\s*】", "[CONT]", effect, flags=re.IGNORECASE)
                effect = re.sub(r"【\s*S\s*】", "[ACT]", effect, flags=re.IGNORECASE)
                effect = re.sub(r"【\s*CXCOMBO\s*】", "[CXCOMBO]", effect, flags=re.IGNORECASE)
                return re.sub(r"\n{3,}", "\n\n", effect).strip()
        return ""
    raise ValueError("card page is missing the Card Text/Abilities section")


def parse_card_page(source: str, series: str) -> dict[str, object]:
    root = parse_html(source)
    card_details = root.find("div", "card_details")
    if card_details is None:
        raise ValueError("card page is missing its card_details section")
    details = card_details.find("div", "details")
    if details is None:
        raise ValueError("card page is missing its details section")

    code_node = details.find("small")
    code_match = CARD_CODE_PATTERN.match(clean_text(code_node.text()) if code_node else "")
    if code_match is None:
        raise ValueError("card page is missing a recognizable card code")
    code = code_match.group(1)

    heading = details.find("h4")
    name = ""
    if heading:
        english_names = [
            clean_text(line)
            for line in heading.text().splitlines()
            if re.search(r"[A-Za-z]", line)
        ]
        if english_names:
            name = english_names[-1]

    values = labeled_values(details)
    required = ("type", "color")
    missing = [field for field in required if field not in values]
    if missing:
        raise ValueError(f"{code}: card page is missing fields: {', '.join(missing)}")

    image_panel = card_details.find("div", "image")
    full_image = image_panel.find("a", "fullview") if image_panel else None
    image_url = (full_image.attrs.get("href") or "") if full_image else ""
    if not IMAGE_PATTERN.fullmatch(image_url):
        raise ValueError(f"{code}: card page has an unsupported image URL")

    set_code = code.split("/", 1)[1].split("-", 1)[0]
    traits = parse_traits(values.get("traits", ("", None))[1])
    return {
        "code": code,
        "series": series,
        "set": f"{series} ({set_code})",
        "type": values["type"][0],
        "name": name,
        "col": values["color"][0],
        "lv": numeric_field(values, "level", code),
        "cost": numeric_field(values, "cost", code),
        "pw": numeric_field(values, "power", code),
        "soul": numeric_field(values, "soul", code),
        "traits": traits,
        "trig": parse_triggers(values.get("trigger", ("", None))[0]),
        "eff": english_card_effect(details),
        "sh": 0,
        "pos": 0,
        "has": False,
        "own": 0,
        "laImg": image_url,
    }


class Fetcher:
    def __init__(self, cache_dir: Path, delay: float, refresh: bool) -> None:
        self.cache_dir = cache_dir
        self.delay = delay
        self.refresh = refresh
        self.lock = threading.Lock()
        self.next_request = 0.0
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def fetch(self, url: str) -> str:
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname != "littleakiba.com":
            raise ValueError(f"refusing to fetch non-LittleAkiba URL: {url}")
        cache_path = self.cache_dir / (hashlib.sha256(url.encode()).hexdigest() + ".html")
        if not self.refresh and cache_path.exists() and time.time() - cache_path.stat().st_mtime < 86400:
            return cache_path.read_text(encoding="utf-8")

        last_error: Exception | None = None
        for attempt in range(4):
            with self.lock:
                wait = self.next_request - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                self.next_request = max(time.monotonic(), self.next_request) + self.delay
            request = Request(
                url,
                headers={
                    "User-Agent": "WeissSchwarzDatabaseCatalogRefresh/1.0",
                    "Accept": "text/html",
                },
            )
            try:
                with urlopen(request, timeout=25) as response:
                    body = response.read(MAX_PAGE_BYTES + 1)
                    if len(body) > MAX_PAGE_BYTES:
                        raise ValueError(f"response exceeds {MAX_PAGE_BYTES} bytes: {url}")
                    charset = response.headers.get_content_charset() or "utf-8"
                    text = body.decode(charset, errors="replace")
                    cache_path.write_text(text, encoding="utf-8")
                    return text
            except HTTPError as error:
                last_error = error
                if error.code not in (429, 500, 502, 503, 504, 525) or attempt == 3:
                    break
            except (URLError, TimeoutError, OSError) as error:
                last_error = error
                if attempt == 3:
                    break
            time.sleep(min(2**attempt, 8))
        raise RuntimeError(f"failed to fetch {url}: {last_error}") from last_error


def deduplicate_cards(cards: list[dict[str, object]]) -> tuple[list[dict[str, object]], int]:
    unique: dict[tuple[str, str], dict[str, object]] = {}
    duplicates = 0
    for card in cards:
        identity = (str(card["code"]), str(card["set"]))
        if identity in unique:
            duplicates += 1
            continue
        unique[identity] = card
    return list(unique.values()), duplicates


def scrape(fetcher: Fetcher, workers: int) -> list[dict[str, object]]:
    from concurrent.futures import ThreadPoolExecutor, as_completed

    listing = fetcher.fetch(LISTING_URL)
    releases = releases_in_range(browse_releases(listing))
    print(f"Selected {len(releases)} releases, inclusive of {START_RELEASE!r} and {END_RELEASE!r}.")

    card_series: dict[str, str] = {}
    for title, href in releases:
        browse_url = urljoin(LISTING_URL, href)
        page = fetcher.fetch(browse_url)
        series = series_from_browse(page)
        ids = card_ids_from_browse(page)
        if not ids:
            raise RuntimeError(f"no card links found on browse page {browse_url}")
        for card_id in ids:
            card_series.setdefault(card_id, series or title)
        print(f"  {title}: {len(ids)} cards")

    cards_by_id: dict[str, dict[str, object]] = {}
    errors: list[str] = []

    def read_card(card_id: str) -> dict[str, object]:
        url = urljoin(LISTING_URL, f"card/{card_id}")
        page = fetcher.fetch(url)
        return parse_card_page(page, card_series[card_id])

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(read_card, card_id): card_id for card_id in card_series}
        for completed, future in enumerate(as_completed(futures), start=1):
            card_id = futures[future]
            try:
                cards_by_id[card_id] = future.result()
            except Exception as error:
                errors.append(f"{card_id}: {error}")
            if completed % 100 == 0 or completed == len(futures):
                print(f"  Read {completed}/{len(futures)} card pages")

    if errors:
        preview = "\n".join(f"  {error}" for error in errors[:20])
        more = f"\n  ... and {len(errors) - 20} more" if len(errors) > 20 else ""
        raise RuntimeError(f"{len(errors)} card pages failed; no catalog changes applied:\n{preview}{more}")

    cards = []
    for card_id in sorted(cards_by_id, key=int):
        cards.append(cards_by_id[card_id])
    cards, duplicate_count = deduplicate_cards(cards)
    if duplicate_count:
        print(f"Skipped {duplicate_count} duplicate code/set card pages.")
    cards.sort(key=lambda card: (str(card["series"]), str(card["code"])))
    return cards


def embedded_catalog(html: bytes) -> tuple[list[dict[str, object]], bytes, bytes]:
    start = html.find(DATA_OPEN)
    if start < 0:
        raise ValueError("embedded card data script was not found")
    start += len(DATA_OPEN)
    end = html.find(DATA_CLOSE, start)
    if end < 0:
        raise ValueError("embedded card data script is not closed")
    encoded = html[start:end].strip()
    try:
        payload = gzip.decompress(base64.b64decode(encoded))
        cards = json.loads(payload)
    except (ValueError, OSError, json.JSONDecodeError) as error:
        raise ValueError(f"could not decode the embedded card catalog: {error}") from error
    if not isinstance(cards, list):
        raise ValueError("embedded card data is not a JSON array")
    return cards, html[:start], html[end:]


def merge_cards(existing: list[dict[str, object]], scraped: list[dict[str, object]]) -> tuple[list[dict[str, object]], int, int]:
    by_identity = {
        (str(card.get("code", "")), str(card.get("set", ""))): index
        for index, card in enumerate(existing)
    }
    if len(by_identity) != len(existing):
        raise ValueError("existing catalog contains duplicate code/set identities")

    added = updated = 0
    replace_fields = (
        "series",
        "set",
        "type",
        "name",
        "col",
        "lv",
        "cost",
        "pw",
        "soul",
        "traits",
        "trig",
        "eff",
        "laImg",
    )
    merged = list(existing)
    for source in scraped:
        key = (str(source["code"]), str(source["set"]))
        missing_fields = [field for field in replace_fields if field not in source]
        if missing_fields:
            raise ValueError(f"{key[0]}: scraped card is missing fields: {', '.join(missing_fields)}")
        if key in by_identity:
            target = dict(merged[by_identity[key]])
            for field in replace_fields:
                target[field] = source[field]
            merged[by_identity[key]] = target
            updated += 1
        else:
            merged.append(dict(source))
            by_identity[key] = len(merged) - 1
            added += 1
    return merged, added, updated


def apply_to_index(index_path: Path, scraped: list[dict[str, object]]) -> tuple[int, int]:
    html = index_path.read_bytes()
    existing, before, after = embedded_catalog(html)
    merged, added, updated = merge_cards(existing, scraped)
    payload = json.dumps(merged, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    encoded = base64.b64encode(gzip.compress(payload, compresslevel=9, mtime=0))
    output = before + encoded + after

    with tempfile.NamedTemporaryFile(dir=index_path.parent, delete=False) as temporary:
        temporary.write(output)
        temp_path = Path(temporary.name)
    try:
        os.chmod(temp_path, stat.S_IMODE(index_path.stat().st_mode))
        os.replace(temp_path, index_path)
    finally:
        if temp_path.exists():
            temp_path.unlink()
    return added, updated


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, default=Path("index.html"), help="app HTML to update")
    parser.add_argument("--apply", action="store_true", help="merge the scrape into the app's embedded catalog")
    parser.add_argument("--output", type=Path, help="optional JSON copy of the scraped card records")
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=Path.home() / ".cache" / "weiss-schwarz-database" / "littleakiba",
        help="HTML response cache directory (default: user cache)",
    )
    parser.add_argument("--delay", type=float, default=0.35, help="minimum seconds between HTTP requests")
    parser.add_argument("--workers", type=int, default=3, help="parallel card-page fetches (maximum 4)")
    parser.add_argument("--refresh", action="store_true", help="ignore cached HTML responses")
    args = parser.parse_args()
    if args.delay < 0 or args.workers < 1 or args.workers > 4:
        parser.error("--delay must be nonnegative and --workers must be between 1 and 4")

    try:
        cards = scrape(Fetcher(args.cache_dir, args.delay, args.refresh), args.workers)
        if args.output:
            args.output.write_text(json.dumps(cards, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"Wrote {len(cards)} cards to {args.output}")
        if args.apply:
            added, updated = apply_to_index(args.index, cards)
            print(f"Updated {args.index}: added {added} cards, refreshed {updated}.")
        else:
            print(f"Dry run: scraped {len(cards)} cards; pass --apply to modify {args.index}.")
    except Exception as error:
        print(f"LittleAkiba refresh failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
