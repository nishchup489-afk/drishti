"""EXTRACTOR_VERSION must rise whenever the same page gives another text."""
from crawler.parser.parser import parse
from crawler.processing import EXTRACTOR_VERSION, process

PAGE = b"""<html lang="en"><head><title> Python\xc2\xa0Generators | Example </title>
<meta name="description" content="How  yield works"></head>
<body><nav><a href="/">Home</a></nav><main><h1>Generators</h1>
<p>A generator   yields one <b>value</b> at a time &amp; needs little memory.</p>
<h2>Example</h2><pre><code class="language-python">def numbers():
    yield 1
</code></pre><ul><li>lazy</li><li>simple</li></ul>
<table><tr><th>Name</th><th>Use</th></tr><tr><td>next()</td><td>one value</td></tr></table>
</main><footer>Example footer</footer></body></html>"""

# The fingerprint of PAGE for each extractor version. If this test fails after an
# intended change, raise EXTRACTOR_VERSION and add a line. Never edit an old line.
FINGERPRINTS = {
    1: "9222f42b28d4f6ac2c22515a17f20e6ed6811338c7c2ef6bff53647c6d1abc8d",
    # Header cells of a table stay in one line.
    2: "49edd74f4c3d55a1ee28a3a01c366dc65e19afdad19490bcede7ed5d98fdc0b8",
}


def test_same_page_and_extractor_version_give_the_same_text():
    [document] = process(parse(url="https://example.com/generators", content=PAGE, content_type="text/html")).documents
    assert EXTRACTOR_VERSION == max(FINGERPRINTS)
    assert document.content_hash == FINGERPRINTS[EXTRACTOR_VERSION]
