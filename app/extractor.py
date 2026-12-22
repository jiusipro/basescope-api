"""Zero-dependency HTML to clean Markdown & structured metadata extractor."""

from html.parser import HTMLParser
import ipaddress
import re
import socket
import urllib.parse
import urllib.request


class ExtractionError(Exception):
    """Raised when a URL cannot be safely fetched or parsed."""


def validate_public_url(url: str) -> str:
    """Ensure URL is http/https and does not target private/loopback networks (SSRF guard)."""
    parsed = urllib.parse.urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ExtractionError("URL must start with http:// or https://")

    hostname = parsed.hostname
    if not hostname:
        raise ExtractionError("Invalid URL hostname.")

    lowered = hostname.lower()
    if lowered in ("localhost", "localhost.localdomain") or lowered.endswith(".local"):
        raise ExtractionError("Private or local hostnames are not allowed.")

    try:
        addr_infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror as exc:
        raise ExtractionError(f"Could not resolve hostname: {hostname}") from exc

    for info in addr_infos:
        ip_str = info[4][0]
        ip_obj = ipaddress.ip_address(ip_str)
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
        ):
            raise ExtractionError("Target resolves to a restricted IP address.")

    return parsed.geturl()


class _MarkdownHTMLParser(HTMLParser):
    """Lightweight HTML parser converting semantic tags to Markdown and collecting metadata."""

    SKIP_TAGS = {"script", "style", "noscript", "svg", "iframe"}
    HEADING_LEVELS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4}

    def __init__(self, base_url: str = ""):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.skip_depth = 0
        self.in_title = False
        self.in_pre = False
        self.in_link = False
        self.link_href = ""
        self.link_text: list[str] = []

        self.title_parts: list[str] = []
        self.meta: dict[str, str] = {}
        self.links: list[dict[str, str]] = []
        self.md_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if tag in self.SKIP_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth > 0:
            return

        if tag == "title":
            self.in_title = True
        elif tag == "meta":
            key = (attr_map.get("property") or attr_map.get("name") or "").lower()
            content = attr_map.get("content", "").strip()
            if key and content:
                self.meta[key] = content
        elif tag in self.HEADING_LEVELS:
            self.md_parts.append(f"\n\n{'#' * self.HEADING_LEVELS[tag]} ")
        elif tag in ("p", "div", "section", "article"):
            self.md_parts.append("\n\n")
        elif tag == "br":
            self.md_parts.append("\n")
        elif tag == "li":
            self.md_parts.append("\n- ")
        elif tag == "pre":
            self.in_pre = True
            self.md_parts.append("\n\n```\n")
        elif tag == "a":
            href = attr_map.get("href", "").strip()
            if href and not href.startswith(("javascript:", "mailto:", "#")):
                self.in_link = True
                self.link_href = urllib.parse.urljoin(self.base_url, href) if self.base_url else href
                self.link_text = []

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in self.SKIP_TAGS:
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        if self.skip_depth > 0:
            return

        if tag == "title":
            self.in_title = False
        elif tag in self.HEADING_LEVELS or tag in ("p", "div"):
            self.md_parts.append("\n")
        elif tag == "pre":
            self.in_pre = False
            self.md_parts.append("\n```\n\n")
        elif tag == "a" and self.in_link:
            text = " ".join("".join(self.link_text).split())
            if text:
                self.md_parts.append(f"[{text}]({self.link_href})")
                self.links.append({"text": text, "url": self.link_href})
            self.in_link = False
            self.link_href = ""
            self.link_text = []

    def handle_data(self, data: str) -> None:
        if self.skip_depth > 0:
            return
        if self.in_title:
            self.title_parts.append(data)
            return
        if self.in_link:
            self.link_text.append(data)
            return
        if self.in_pre:
            self.md_parts.append(data)
        else:
            collapsed = re.sub(r"[ \t\r\n]+", " ", data)
            if collapsed:
                self.md_parts.append(collapsed)


def extract_from_html(html: str, base_url: str = "") -> dict:
    """Convert raw HTML into clean Markdown and structured metadata."""
    parser = _MarkdownHTMLParser(base_url=base_url)
    parser.feed(html)
    parser.close()

    raw_md = "".join(parser.md_parts)
    clean_md = re.sub(r"\n{3,}", "\n\n", raw_md).strip()
    title = " ".join("".join(parser.title_parts).split()) or parser.meta.get("og:title", "")

    return {
        "url": base_url,
        "title": title,
        "description": parser.meta.get("description") or parser.meta.get("og:description", ""),
        "og": {k: v for k, v in parser.meta.items() if k.startswith("og:")},
        "markdown": clean_md,
        "links": parser.links[:100],
        "word_count": len(clean_md.split()),
    }


def fetch_and_extract(url: str, max_bytes: int = 1_500_000) -> dict:
    """Fetch a public URL safely and extract clean Markdown + metadata."""
    safe_url = validate_public_url(url)
    req = urllib.request.Request(
        safe_url,
        headers={
            "User-Agent": "BaseScope-Extractor/1.0 (+https://basescope.local)",
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            content_type = resp.headers.get("Content-Type", "")
            if "html" not in content_type.lower() and "text/" not in content_type.lower():
                raise ExtractionError(f"Unsupported Content-Type: {content_type}")
            raw = resp.read(max_bytes)
            encoding = resp.headers.get_content_charset() or "utf-8"
            html = raw.decode(encoding, errors="replace")
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError(f"Failed to fetch URL: {exc}") from exc

    return extract_from_html(html, base_url=safe_url)
