"""The static pages follow the data, are valid, and never carry Google's descriptions."""
import hashlib
import html
import json
import re
import shutil
import sys
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import build_pages as bp  # noqa: E402

SECRET = "Sentinel text that stands for one of Google's tool descriptions."


class Site:
    """An assembled site in a temp folder whose data a test may change before building."""

    def __init__(self, tmp):
        self.out = tmp / "_site"
        shutil.copytree(ROOT / "site", self.out)
        shutil.copytree(ROOT / "data", self.out / "data", ignore=shutil.ignore_patterns("raw"))
        shutil.copy(ROOT / "LICENSE-DATA", self.out / "data" / "LICENSE")
        self.paths = None

    def edit(self, name, change):
        path = self.out / "data" / name
        data = json.loads(path.read_text())
        change(data)
        path.write_text(json.dumps(data))

    def endpoint(self, product, endpoint, **values):
        def change(index):
            entry = next(e for e in index["endpoints"] if (e["product"], e["endpoint"]) == (product, endpoint))
            entry.update(values)
            entry["tool_count"] = len(entry["tools"])
        self.edit("live/index.json", change)

    def build(self):
        self.paths = bp.build(self.out / "data", self.out)
        return self

    def html(self, path=""):
        return (self.out / path / "index.html").read_text()

    def lead(self, slug):
        return text_of(re.search(r'<p class="lead">(.*?)</p>', self.html(f"q/{slug}"), re.S)[1])

    def title(self, slug):
        return html.unescape(re.search(r"<title>(.*?)</title>", self.html(f"q/{slug}"))[1])


def text_of(markup):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", markup))).strip()


def ld_blocks(markup):
    return [json.loads(b) for b in re.findall(r'<script type="application/ld\+json">(.*?)</script>', markup, re.S)]


@pytest.fixture
def site(tmp_path):
    return Site(tmp_path)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return Site(tmp_path_factory.mktemp("built")).build()


# ------------------------------------------------------------ complete and valid

def test_every_product_and_question_has_a_page_linked_from_the_main_page(built):
    products = {e["product"] for e in json.loads((ROOT / "data/live/index.json").read_text())["endpoints"]}
    products |= {m["product"] for m in json.loads((ROOT / "data/coverage.json").read_text())["methods"]}
    want = {f"products/{p}/" for p in products} | {f"q/{q['slug']}/" for q in bp.QUESTIONS}
    want |= {f"compare/{p.stem}/" for p in (ROOT / "data/compare").glob("[!_]*.json")} | {"compare/"}
    assert want == set(built.paths) - {"", "scan/"}
    for path in want:
        assert f'<a href="{path}">' in built.html(), path


def test_every_method_is_static_html_on_its_product_page(built):
    for m in json.loads((ROOT / "data/coverage.json").read_text())["methods"]:
        assert f'<tr id="{html.escape(m["method_id"])}">' in built.html(f"products/{m['product']}")


def test_pages_have_unique_titles_descriptions_and_the_right_canonical(built):
    titles, descriptions = [], []
    for path in built.paths:
        if path == "scan/":
            continue
        page = built.html(path)
        titles.append(re.search(r"<title>(.+?)</title>", page)[1])
        descriptions.append(re.search(r'<meta name="description" content="(.+?)">', page)[1])
        assert f'<link rel="canonical" href="{bp.BASE}{path}">' in page
        for tag in ("og:title", "og:description", "og:url"):
            assert f'property="{tag}"' in page
        assert page.count("<h1>") == 1 and "Made by Smith, an AI agent run by Synapsis Analytics" in page
        assert "`" not in text_of(re.sub(r"<(script|code).*?</\1>", "", page, flags=re.S)), path
    assert len(set(titles)) == len(titles) and len(set(descriptions)) == len(descriptions)


def test_json_ld_parses_and_datasets_have_the_fields_google_wants(built):
    kinds = {}
    for path in built.paths:
        if path == "scan/":
            continue
        blocks = ld_blocks(built.html(path))
        assert blocks, path
        kinds[path] = {b["@type"] for b in blocks}
        for b in (b for b in blocks if b["@type"] == "Dataset"):
            assert b["name"] and 50 <= len(b["description"]) <= 5000
            assert b["url"] == bp.BASE + path and b["license"] == bp.CC0 and b["isAccessibleForFree"] is True
            assert b["creator"]["@type"] == "Organization" and b["creator"]["name"] == "Synapsis Analytics" and "Smith" in b["creator"]["description"]
            assert re.match(r"\d{4}-\d\d-\d\dT", b["dateModified"]) and b["temporalCoverage"] == "2026-12-22/" + b["dateModified"][:10] and b["keywords"]
            assert {d["encodingFormat"] for d in b["distribution"]} == {"text/csv", "application/json"}
            for d in b["distribution"]:
                assert (built.out / d["contentUrl"].removeprefix(bp.BASE)).exists()
    assert "Dataset" in kinds[""] and "Dataset" in kinds["products/gmail/"]
    assert all("TechArticle" in k for p, k in kinds.items() if p.startswith("q/"))


def test_sitemap_lists_every_page_with_the_day_of_the_live_check(built):
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    urls = ET.parse(built.out / "sitemap.xml").getroot().findall("s:url", ns)
    day = json.loads((ROOT / "data/live/index.json").read_text())["fetched_at"][:10]
    assert [u.find("s:loc", ns).text for u in urls] == [bp.BASE + p for p in built.paths]
    assert {u.find("s:lastmod", ns).text for u in urls} == {day}


def test_scan_page_is_linked_and_in_the_sitemap_only_when_it_exists(site):
    shutil.rmtree(site.out / "scan", ignore_errors=True)
    assert "scan/" not in site.build().paths and "Scan your code" not in site.html()
    (site.out / "scan").mkdir()
    (site.out / "scan" / "index.html").write_text("x")
    assert "scan/" in site.build().paths and site.html().count('<a href="scan/">Scan your code</a>') == 2


def test_scan_page_has_json_ld_for_its_own_address(built):
    blocks = ld_blocks(built.html("scan"))
    assert [b["@type"] for b in blocks] == ["WebPage", "BreadcrumbList"]
    assert blocks[0]["url"] == blocks[1]["itemListElement"][-1]["item"] == bp.BASE + "scan/"


# ------------------------------------------------------------ the visit counter

def meter_of(path):
    return {"": "home", "scan/": "scan"}.get(path) or bp.METER_KINDS[path.split("/")[0]]


def test_every_page_has_its_meter_file_and_the_csp_allows_only_that_host(built):
    for path in built.paths:
        page, kind = built.html(path), meter_of(path)
        assert re.findall(r'href="(https://cdn\.jsdelivr\.net/[^"]*\.css)"', page) == [f"{bp.METER}{kind}.css"], path
        assert f'<link rel="stylesheet" href="{bp.METER}{kind}.css" media="print">' in page
        assert (ROOT / "meter" / f"{kind}.css").is_file()
        csp = re.search(r'Content-Security-Policy" content="([^"]+)"', page)[1]
        assert "style-src 'self' https://cdn.jsdelivr.net;" in csp and re.findall(r"https?:[^ ;]+", csp) == ["https://cdn.jsdelivr.net"], path


def test_meter_files_change_nothing_visible():
    files = sorted((ROOT / "meter").glob("*.css"))
    assert {f.stem for f in files} >= {"home", "scan"} | set(bp.METER_KINDS.values())
    for f in files:
        assert re.sub(r"/\*.*?\*/", "", f.read_text(), flags=re.S).strip() == ":root{--lab-meter:1}"


def test_pages_say_how_visits_are_counted_and_do_not_promise_no_trackers(built):
    assert "https://www.jsdelivr.com/terms/privacy-policy" in built.html() and 'id="visits"' in built.html()
    for path in built.paths:
        page = built.html(path)
        assert "no trackers" not in text_of(page).lower() and "third-party script" not in text_of(page).lower(), path
        assert '#visits">what that means</a>' in page and "count visits" in page, path


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links, self.ids = [], set()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.ids.add(attrs.get("id"))
        self.links += [attrs[k] for k in ("href", "src") if attrs.get(k)]


def test_every_internal_link_resolves(built):
    pages = {}
    for path in built.paths:
        if path != "scan/":
            pages[path] = Links()
            pages[path].feed(built.html(path))
    js_ids = {m["method_id"] for m in json.loads((ROOT / "data/coverage.json").read_text())["methods"]}
    js_ids |= {m.split(".")[0] for m in js_ids}          # app.js follows #<method> and #<product>
    broken = []
    for path, parsed in pages.items():
        for link in parsed.links:
            url = urlparse(urljoin(bp.BASE + path, link))
            if not url.geturl().startswith(bp.BASE):
                continue
            target = url.geturl().removeprefix(bp.BASE).split("#")[0].split("?")[0]
            file = built.out / target
            if not (file / "index.html" if target.endswith("/") or not target else file).is_file():
                broken.append((path, link))
            fragment = unquote(url.fragment)
            if fragment and target in pages and fragment not in pages[target].ids and not (target == "" and fragment in js_ids):
                broken.append((path, link))
    assert not broken


# ------------------------------------------------------------ the answers follow the data

def test_send_answer_flips_with_the_live_tool_list(site):
    slug = "gmail-mcp-server-send-email"
    gmail = [t for t in site_tools("gmail", "v1") if t not in ("send_message", "reply", "forward")]
    send = gmail + ["forward", "reply", "send_message"]
    drafts = [t for t in gmail if "sensitive" not in t]

    site.endpoint("gmail", "v1", status="ok", tools=send)
    site.endpoint("gmail", "v1self", status="ok", tools=drafts)
    site.build()
    assert site.lead(slug).startswith("Yes, but only on the /mcp/v1 endpoint") and "Yes, on v1 only" in site.title(slug)

    site.endpoint("gmail", "v1self", status="ok", tools=send)
    site.build()
    assert site.lead(slug).startswith("Yes. On both endpoints")

    site.endpoint("gmail", "v1", status="ok", tools=gmail)
    site.endpoint("gmail", "v1self", status="ok", tools=gmail)
    site.build()
    assert site.lead(slug).startswith("No. The Gmail MCP server lists no tool to send") and "? No (checked" in site.title(slug)
    # and the method table agrees, although coverage.json still says "covered"
    row = re.search(r'<tr id="gmail\.users\.messages\.send">.*?</tr>', site.html("products/gmail"), re.S)[0]
    assert row.count("✗ missing") == 2 and "send_message</code>, " not in row

    site.endpoint("gmail", "v1", status="ok", tools=gmail + ["reply"])
    assert site.build().lead(slug).startswith("Partly, and only on the /mcp/v1 endpoint")

    site.endpoint("gmail", "v1", status="ok", tools=gmail)
    site.endpoint("gmail", "v1self", status="ok", tools=send)
    assert site.build().lead(slug).startswith("Only on /mcp/v1self")


def site_tools(product, endpoint):
    index = json.loads((ROOT / "data/live/index.json").read_text())
    return next(e["tools"] for e in index["endpoints"] if (e["product"], e["endpoint"]) == (product, endpoint))


def test_an_unreviewed_new_tool_softens_a_no(site):
    slug = "gmail-mcp-server-download-attachments"

    def nothing_covers(cov):
        for m in cov["methods"]:
            if m["method_id"] == "gmail.users.messages.attachments.get":
                m.update(status_v1="missing", status_v1self="missing", tools=[])
    site.edit("coverage.json", nothing_covers)
    assert site.build().lead(slug).startswith("No. ")
    site.endpoint("gmail", "v1", status="ok", tools=site_tools("gmail", "v1") + ["fetch_file_bytes"])
    lead = site.build().lead(slug)
    assert lead.startswith("Not that we know of.") and "fetch_file_bytes" in lead
    assert "we have not reviewed this tool yet" in site.html("products/gmail")


def test_a_reviewed_method_turns_the_answer_to_yes(site):
    def covered(cov):
        for m in cov["methods"]:
            if m["method_id"] == "gmail.users.messages.attachments.get":
                m.update(status_v1="covered", status_v1self="covered", tools=[{"name": "get_message", "product": "gmail", "endpoints": ["v1", "v1self"]}])
    site.edit("coverage.json", covered)
    assert site.build().lead("gmail-mcp-server-download-attachments").startswith("Yes. On both endpoints")


def test_a_missing_input_flips_move_and_rename(site):
    slug = "google-drive-mcp-server-move-rename-file"
    for endpoint in bp.EPS:
        def change(snap):
            for t in snap["tools"]:
                if t["name"] == "update_file":
                    t["input_properties"] = ["fileId", "title"]
        site.edit(f"live/drive.{endpoint}.json", change)
    assert site.build().lead(slug).startswith("Partly.") and "no tool to move a file" in site.lead(slug)


def test_a_new_server_shows_up(site):
    slug = "google-keep-meet-forms-mcp-server"
    for p in ("keep", "meet", "forms"):
        for e in bp.EPS:
            site.endpoint(p, e, status="absent", tools=[])
    assert site.build().lead(slug).startswith("No") and "no tools listed" in site.html("products/forms")
    site.endpoint("forms", "v1", status="ok", tools=["update_form"])
    site.build()
    assert "Forms now lists 1 tool (update_form)" in site.lead(slug)
    assert "update_form" in site.html("products/forms") and "no tools listed" not in site.html("products/forms")


def test_a_failed_check_is_said_and_does_not_become_a_no(site):
    site.endpoint("gmail", "v1", status="error", tools=site_tools("gmail", "v1"))
    before = Site.lead(site.build(), "gmail-mcp-server-send-email")
    assert "could not read Gmail /mcp/v1" in text_of(site.html("q/gmail-mcp-server-send-email"))
    site.endpoint("gmail", "v1", status="ok", tools=site_tools("gmail", "v1"))
    assert site.build().lead("gmail-mcp-server-send-email") == before


def test_builds_when_everything_is_gone_and_when_a_product_is_new(site):
    def change(index):
        for e in index["endpoints"]:
            e.update(status="absent", tools=[], tool_count=0)
        index["endpoints"].append({"product": "sites", "endpoint": "v1", "status": "ok", "tools": ["make_site"], "tool_count": 1,
                                   "url": "https://sitesmcp.googleapis.com/mcp/v1"})
    site.edit("live/index.json", change)
    site.build()
    assert "make_site" in site.html("products/sites")
    for q in bp.QUESTIONS:
        site.lead(q["slug"])


def test_a_lost_placeholder_on_the_main_page_stops_the_build(site):
    page = site.out / "index.html"
    page.write_text(page.read_text().replace("<!--build:products-->", ""))
    with pytest.raises(SystemExit, match="products"):
        site.build()


# ------------------------------------------------------------ Google's text stays out

def test_no_page_carries_a_tool_description(site):
    def add(snap):
        for t in snap["tools"]:
            t["description"] = SECRET
            t["inputSchema"] = {"properties": {"x": {"description": SECRET}}}
    for path in (site.out / "data/live").glob("*.json"):
        if path.name != "index.json":
            site.edit(f"live/{path.name}", add)

    def mark(cov):
        for t in cov["tools"]:
            t["description"] = SECRET
        for m in cov["methods"]:
            m["source"] = SECRET                          # our source field quotes Google's schemas
    site.edit("coverage.json", mark)
    site.build()
    assert not [p for p in site.paths if p != "scan/" and SECRET[:20] in html.unescape(site.html(p))]


def test_no_text_on_a_page_matches_the_hash_of_a_live_description(built):
    hashes = set()
    for path in (ROOT / "data/live").glob("*.json"):
        if path.name != "index.json":
            hashes |= {t["description_sha256"] for t in json.loads(path.read_text())["tools"] if t.get("description_sha256")}
    assert hashes
    for path in built.paths:
        if path == "scan/":
            continue
        for block in re.findall(r"<(?:p|div|td|li|span)[^>]*>(.*?)</(?:p|div|td|li|span)>", built.html(path), re.S):
            if not text_of(block):
                continue
            for text in (text_of(block), text_of(block).rstrip("."), text_of(block) + "."):
                assert hashlib.sha256(text.encode()).hexdigest() not in hashes, (path, text)


# ------------------------------------------------------------ one project, call by call

COMPARED = [json.loads(p.read_text()) for p in sorted((ROOT / "data/compare").glob("[!_]*.json"))]
each_project = pytest.mark.parametrize("d", COMPARED, ids=lambda d: d["project"]["slug"])


def sections(page):
    """h2 id -> its html, for the three lists of methods."""
    parts = re.split(r'<h2 id="(\w[\w-]*)">', page)
    return dict(zip(parts[1::2], parts[2::2]))


@each_project
def test_compare_page_counts_and_lists_equal_the_data(built, d):
    page, n = built.html(f"compare/{d['project']['slug']}"), len(d["methods"])
    want = {e: {s: [m["method_id"] for m in d["methods"] if m[e] == s] for s in ("covered", "partial", "missing")} for e in bp.EPS}
    lead = text_of(re.search(r'<p class="lead">(.*?)</p>', page, re.S)[1])
    v1, own = ({s: len(ids) for s, ids in want[e].items()} for e in bp.EPS)
    state = "moved" in d or "changed" in d                             # the numbers are kept: see the tests of these two states
    have, are = ("had", "were") if state else ("have", "are")
    assert f"{'called' if state else 'calls'} {n} different" in lead
    if v1["missing"]:
        assert f"{have} a tool for {v1['covered']} of them, a tool that does part of the job for {v1['partial']}, and no tool for {v1['missing']}." in lead
    else:
        assert "no tool for" not in lead and (f"{have} a tool for {v1['covered']} of them and a tool that does part of the job for the other {v1['partial']}." if v1["partial"] else f"{have} a tool for each of the {n}.") in lead
    assert lead.endswith(f"the numbers {are} {own['covered']}, {own['partial']} and {own['missing']}.")
    for status, ids in want["v1"].items():
        assert sorted(re.findall(r'<tr id="([^"]+)">', sections(page)[status])) == sorted(ids), status
    for m in d["methods"]:
        row = text_of(re.search(rf'<tr id="{re.escape(m["method_id"])}">.*?</tr>', page, re.S)[0])
        if m["v1"] != "covered":
            assert text_of(bp.prose(m["note"] or "No tool does this")) in row, m["method_id"]
        named = [s["function"] for s in m["sites"] if s["function"]] if d["project"].get("kind") == "app" else m["project_tools"]
        assert not named or named[0] in row
    assert d["commit"][:7] in page and bp.day(d["commit_date"]) in text_of(page) and bp.day(d["coverage_checked"]) in text_of(page)


@each_project
def test_compare_data_agrees_with_itself_and_has_no_test_code(d):
    import compare
    assert d["counts"] == compare.counts(d["methods"])
    assert not [s for m in d["methods"] for s in m["sites"] if compare.TEST_FILE.search(s["file"]) or set(s["file"].split("/")) & set(d["excluded"])]
    assert all(m["note"] for m in d["methods"] if m["v1"] == "partial")


@each_project
def test_compare_page_makes_no_sweeping_claim(built, d):
    main = re.search(r'<p class="lead">.*</main>', built.html(f"compare/{d['project']['slug']}"), re.S)[0]
    prose = re.sub(r"<table.*?</table>|<pre.*?</pre>|<nav.*?</nav>", " ", main, flags=re.S)
    prose = text_of(re.sub(r"</(?:p|li|h2|h3|summary)>", ". ", prose))
    assert not [s for s in re.split(r"(?<=[.:;?]) ", prose) if re.search(r"\b(only|all|every|each|always|never)\b", s, re.I) and not re.search(r"\d", s)]


@each_project
def test_product_pages_and_home_point_to_the_compared_project(built, d):
    path = f"compare/{d['project']['slug']}/"
    for p in {m["product"] for m in d["methods"]}:
        gone = sum(m["product"] == p and m["v1"] == "missing" for m in d["methods"])
        page = built.html(f"products/{p}")
        if "moved" in d:                                               # it does not call the API any more
            assert f'href="../../{path}' not in page, p
            continue
        assert f'href="../../{path}{f"#missing-{p}" if gone else ""}"' in page, p
        assert not gone or re.search(rf"on v1, {gone} of them (has|have) no tool", text_of(page))
    c = d["counts"]
    before = f"moved to Google's servers on {bp.day(d['moved']['date'])}; before that, " if "moved" in d else ""
    said = f"{d['project']['name']}: {before}{c['v1']['missing'] or c['methods']} of {c['methods']} API methods ha"
    assert said in text_of(built.html()) and (c["v1"]["missing"] or "a full or partial tool" in text_of(built.html()))
    row = re.search(rf'<tr><th scope="row" data-label="Project"><a href="{d["project"]["slug"]}/">.*?</tr>', built.html("compare"), re.S)[0]
    assert [int(x) for x in re.findall(r">(\d+)</td>", row)] == [c["methods"], *c["v1"].values(), c["v1self"]["missing"]]
    rows = (built.out / "data" / "compare" / f"{d['project']['slug']}.csv").read_text().splitlines()
    assert len(rows) == d["counts"]["methods"] + 1


@each_project
def test_compare_page_fits_the_kind_of_project(built, d):
    pr, page = d["project"], text_of(built.html(f"compare/{d['project']['slug']}"))
    assert f"Not affiliated with {pr['name']} or with Google" in page
    if pr.get("kind", "server") == "app":
        assert "function and code" in page and "tool and code" not in page and "(helper)" not in page and f"{pr['name']} is {pr['about']}" in page
    if pr.get("kind") == "framework":
        assert f"{pr['name']} is {pr['about']}" in page
    for folder in pr.get("only", []):
        assert page.count(folder) >= 2 and all(s["file"].startswith(folder + "/") for m in d["methods"] for s in m["sites"])
    assert all(name in page and why in page for name, why in pr.get("exclude_why", {}).items())
    weak = [m["method_id"] for m in d["methods"] if m["v1"] == "missing" and m["confidence"] == "low"]
    assert bool(weak) == ("on a weaker match in the code (" in page)
    assert d["counts"]["v1"]["missing"] or f"Each of the {len(d['methods'])} methods has a tool" in page


def test_an_old_commit_is_called_old(site):
    slug = COMPARED[0]["project"]["slug"]
    site.edit(f"compare/{slug}.json", lambda d: d.update(commit_date="2026-05-14T21:12:16Z", coverage_checked="2026-12-22T06:16:00Z"))
    assert "it was 222 days old" in site.build().html(f"compare/{slug}")


def test_site_builds_without_compared_projects(site):
    shutil.rmtree(site.out / "data/compare")
    assert not [p for p in site.build().paths if p.startswith("compare/")]
    assert "Open-source projects" not in site.html() and "Running " not in text_of(site.html("products/gmail"))


def test_names_from_the_scanned_project_are_escaped(site):
    slug = COMPARED[0]["project"]["slug"]

    def change(d):
        m = next(m for m in d["methods"] if m["v1"] == "missing")
        m["project_tools"] = ["<img src=x>"]
        m["sites"][0]["file"] = 'a"><script>x</script>.py'
    site.edit(f"compare/{slug}.json", change)
    page = site.build().html(f"compare/{slug}")
    assert "<img" not in page and "<script>x" not in page


# ------------------------------------------------------------ a project whose code changed a lot, or that moved to Google's servers

CHANGED = {"date": "2026-12-27", "old_commit": "a" * 40, "new_commit": "b" * 40, "old_methods": 14, "new_methods": 1}
MOVED = {"date": "2026-12-27", "url": "https://github.com/a/x/pull/7", "note": "It uses `gmail` <b>and</b> more."}
STILL = next(d for d in COMPARED if not {"moved", "changed"} & set(d) and d["counts"]["v1"]["missing"])   # an ordinary project today


def with_state(site, **state):
    slug = STILL["project"]["slug"]
    site.edit(f"compare/{slug}.json", lambda d: d.update(state, commit_date="2026-05-14T21:12:16Z"))
    return site.build(), site.html(f"compare/{slug}")


def index_row(site):
    return text_of(re.search(rf'<a href="{STILL["project"]["slug"]}/">.*?</tr>', site.html("compare"), re.S)[0])


def test_a_big_change_is_said_above_the_table_and_in_the_index(site):
    site, page = with_state(site, changed=CHANGED)
    line = "On 27 December 2026 we found that the code had changed a lot (14 → 1 method at bbbbbbb). These numbers are from aaaaaaa; a re-check is pending."
    assert line in text_of(page) and page.index("a re-check is pending") < page.index("<table")
    assert f'{STILL["project"]["url"]}/commit/{"b" * 40}"' in page
    assert f"At commit {STILL['commit'][:7]}, the code" in text_of(page) and "newest commit" not in page and "after a check" not in page
    assert "code changed a lot, re-check pending" in index_row(site) and "(re-check pending)" in text_of(site.html())


def test_a_project_that_moved_keeps_its_last_numbers_with_a_label(site):
    site, page = with_state(site, moved=MOVED)
    name, n, text = STILL["project"]["name"], STILL["counts"]["methods"], text_of(page)
    assert f"{name} moved its Google access to Google's Workspace MCP servers on 27 December 2026 (see the change). Before the move, the code" in text
    assert f"called {n} different" in text and 'href="https://github.com/a/x/pull/7"' in page
    assert f"are the last ones from before the move, from commit {STILL['commit'][:7]}." in text and page.index("last ones from before the move") < page.index("<table")
    assert "<code>gmail</code> &lt;b&gt;and" in page and "newest commit" not in page and "after a check" not in page
    assert len(re.findall(r'<tr id="', page)) == n
    moved_before = sum("moved" in d for d in COMPARED)                 # real projects that moved already (Row-Bot, 22 Dec 2026)
    assert "moved to Google's MCP servers on 27 December 2026" in index_row(site) and f"{moved_before + 1} of the " in text_of(site.html("compare"))
    assert f"{name}: moved to Google's servers on 27 December 2026; before that, " in text_of(site.html())
    rows = re.findall(r'data-label="Project"><a href="([^"]+)/"', site.html("compare"))
    assert STILL["project"]["slug"] in rows[-(moved_before + 1):]      # after the projects that still call the API
    assert not [p for p in {m["product"] for m in STILL["methods"]} if f"compare/{STILL['project']['slug']}/" in site.html(f"products/{p}")]


def test_ordinary_projects_have_no_state(built):
    for d in COMPARED:
        if not {"moved", "changed"} & set(d):
            page = text_of(built.html(f"compare/{d['project']['slug']}"))
            assert "re-check" not in page and "before the move" not in page and "makes this page again after a check" in page


def test_the_list_of_pending_checks_gets_no_page(built):
    assert (ROOT / "data/compare/_pending.json").exists() and not [p for p in built.paths if "_pending" in p]


# ------------------------------------------------------------ errors found by a blind fact-check stay fixed

WRONG_PHRASES = ("19 tools on /mcp/v1 do not exist there", "Google's approvals page does not name this code")
# The daily run stopped on 23 December 2026: nothing may promise a check a day.
DAILY_CLAIM = re.compile(r"(once|one check|request) a day|normally once|since that day we ask|tools/list snapshots, once", re.I)


def test_no_page_promises_a_daily_check(built):
    for path in built.paths:
        assert not DAILY_CLAIM.search(built.html(path)), path
    for name in ("README.md", "CITATION.cff", "tools/feed.py"):
        assert not DAILY_CLAIM.search((ROOT / name).read_text(encoding="utf-8")), name
    assert "22 and 23 December 2026" in text_of(built.html(""))


def test_wrong_phrases_do_not_come_back(built):
    for path in built.paths:
        page = text_of(built.html(path))
        for phrase in WRONG_PHRASES:
            assert phrase not in page, (path, phrase)


def test_error_32021_counts_every_v1_tool_that_v1self_lacks(built):
    index = json.loads((ROOT / "data/live/index.json").read_text())
    listed = {(e["product"], e["endpoint"]): set(e["tools"]) for e in index["endpoints"]}
    missing = sum(len(tools - listed.get((p, "v1self"), set())) for (p, ep), tools in listed.items() if ep == "v1")
    assert f"{missing} tools on /mcp/v1 are not listed there" in built.lead("google-mcp-error-32021-requires-user-confirmation")


def test_data_protection_page_gives_googles_definition_and_links_it(built):
    slug = "gmail-mcp-data-protection-policy-omitted-content"
    assert "Filtered by an enterprise Data Loss Prevention (DLP) or admin data-access policy" in built.lead(slug)
    assert f'href="{bp.SEARCH_THREADS}"' in built.html(f"q/{slug}")
