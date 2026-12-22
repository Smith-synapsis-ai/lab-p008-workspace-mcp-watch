import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import docs_ref  # noqa: E402

HTML = """<html><nav data-x="{n}">menu</nav><div class="devsite-article-body clearfix">
<h2 id="toolset-endpoints">E</h2><table><tr><th>Product toolset</th></tr><tr><td>Gmail</td></tr></table>
<h2 id="gmail">Gmail toolsets</h2><table><thead><tr><th>Tool</th><th>Description</th><th>Access</th>
<th>Toolsets</th></tr></thead><tbody>
<tr><td><a href="#"><code>send_message</code></a></td><td>Sends.<br>See <code>reply</code></td><td>Write</td>
<td><code>/mcp/v1</code> only</td></tr>
<tr><td><code>get_message</code></td><td>Gets</td><td>Read-only</td>
<td><code>/mcp/v1</code>, <code>/mcp/v1self</code></td></tr></tbody></table></div>
<footer>{n}</footer><p>Last updated 2026-12-17 UTC.</p></html>"""


def test_parse_page():
    got = docs_ref.parse_page(HTML.replace("{n}", "1"))
    assert got["products"] == {"gmail": [
        {"name": "get_message", "access": "Read-only", "endpoints": ["v1", "v1self"]},
        {"name": "send_message", "access": "Write", "endpoints": ["v1"]}]}
    assert got["page_last_updated"] == "2026-12-17"


def test_hash_follows_the_article_only():
    a, b = (docs_ref.parse_page(HTML.replace("{n}", n))["sha256"] for n in "12")
    assert a == b != docs_ref.parse_page(HTML.replace("Sends.", "Sent."))["sha256"]


def write_index(tmp_path):
    (tmp_path / "live").mkdir()
    (tmp_path / "live/index.json").write_text(json.dumps({"fetched_at": "2026-12-22T06:23:00Z", "endpoints": [
        {"product": "gmail", "endpoint": "v1", "status": "ok", "tools": ["get_message", "new_tool"]},
        {"product": "gmail", "endpoint": "v1self", "status": "ok", "tools": ["get_message"]},
        {"product": "keep", "endpoint": "v1", "status": "empty", "tools": []}]}))


def test_compare(tmp_path):
    write_index(tmp_path)
    got = docs_ref.run(html=HTML, data_dir=tmp_path)
    assert got["compared"][0]["in_docs_not_live"] == ["send_message"]
    assert got["compared"][0]["in_live_not_docs"] == ["new_tool"]
    assert got["differences"] == 2
    assert [p["product"] for p in got["not_on_page"]] == ["keep"]


def test_unreadable_page_keeps_last_copy(tmp_path):
    write_index(tmp_path)
    docs_ref.run(html=HTML, data_dir=tmp_path)
    before = (tmp_path / "docs/tool-reference.json").read_text()
    assert docs_ref.run(html="<html>redesigned</html>", data_dir=tmp_path)["differences"] == 2
    assert (tmp_path / "docs/tool-reference.json").read_text() == before
