"""Lookups against free scholarly indexes (OpenAlex, Crossref) with a small on-disk cache."""
from __future__ import annotations

import http.client
import ipaddress
import json
import os
import re
import socket
import threading
import xml.etree.ElementTree as ET
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__

OPENALEX = "https://api.openalex.org"
S2 = "https://api.semanticscholar.org/graph/v1"
CROSSREF = "https://api.crossref.org"
_MISS = {"__refmark_miss__": True}
HIT_TTL = 7 * 24 * 3600  # an index answer is reused for a week (retractions and corrections appear later)
MISS_TTL = 24 * 3600  # a "not found" for a day: a new paper may be indexed tomorrow
# OSError covers URLError, timeouts and resets; HTTPException covers IncompleteRead/RemoteDisconnected/InvalidURL
NET_ERRORS = (OSError, http.client.HTTPException, ValueError, UnicodeError)
SUFFIXES = {"jr", "jr.", "sr", "sr.", "ii", "iii", "iv", "phd", "md"}


def year_of(value) -> int | None:
    """2020, "2020", "2020-01-01" -> 2020; anything else -> None (index data is not always clean)."""
    m = re.match(r"\s*(\d{4})", str(value)) if value is not None else None
    return int(m.group(1)) if m else None


def family(name: str) -> str:
    """'John Smith Jr.' -> 'Smith'; 'Laurens van der Maaten' -> 'Maaten' (particles are handled by the matcher)."""
    tail = [p.strip().lower() for p in name.split(",")[1:]]
    if tail and all(t in SUFFIXES for t in tail):  # "John Smith, Jr." is "John Smith" with a suffix
        name = name.split(",")[0]
    if "," in name:  # "Smith, John" / "Smith, Jr., John"
        head = name.split(",")[0].strip()
        if head and head.lower() not in SUFFIXES:
            return head  # keep compound surnames whole: "van der Maaten", "García Márquez"
    parts = [p for p in name.split() if p.lower() not in SUFFIXES]
    return parts[-1] if parts else name.strip()


RETRACTION_TYPES = ("retraction", "withdrawal", "removal")
OA_FIELDS ="id,doi,title,display_name,publication_year,authorships,is_retracted,primary_location"


@dataclass
class Work:
    source: str
    title: str
    year: int | None = None
    authors: list[str] = field(default_factory=list)  # family names
    doi: str | None = None
    venue: str | None = None
    retracted: bool = False
    given: list[str] = field(default_factory=list)  # Crossref given names: some deposits swap them with family
    other_years: list[int] = field(default_factory=list)  # online-first vs print: both are "the" year
    updates: list[list[str]] = field(default_factory=list)  # Crossref notices: [type, notice DOI]

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def _duration(seconds: float) -> str:
    return f"{seconds / 3600:.1f} h" if seconds >= 5400 else f"{max(1, round(seconds / 60))} min" if seconds >= 90 \
        else f"{int(seconds)} s"


def _is_public(address: str) -> bool:
    """A global address; NAT64 (64:ff9b::/96) and IPv4-mapped forms are judged by the IPv4 address inside."""
    ip = ipaddress.ip_address(address.split("%")[0])
    if ip.is_multicast:
        return False
    if ip.version == 6:
        if ip in ipaddress.ip_network("::/96"):  # deprecated IPv4-compatible form, "::127.0.0.1"
            return False
        if ip.ipv4_mapped is not None:
            return ip.ipv4_mapped.is_global
        if ip in ipaddress.ip_network("64:ff9b::/96") or ip in ipaddress.ip_network("64:ff9b:1::/48"):
            return ipaddress.ip_address(int(ip) & 0xFFFFFFFF).is_global
    return ip.is_global


def _public_socket(host: str, port: int, timeout) -> socket.socket:
    """Resolve once, refuse if any address is not public, and connect to exactly those addresses, so a DNS
    answer cannot change between the check and the connection (DNS rebinding)."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    for *_, addr in infos:
        if not _is_public(addr[0]):
            raise OSError(f"refusing non-public address {addr[0]} for {host}")
    last: OSError = OSError(f"no address for {host}")
    for fam, typ, proto, _, addr in infos:
        sock = socket.socket(fam, typ, proto)
        try:
            sock.settimeout(timeout)
            sock.connect(addr)
            return sock
        except OSError as e:
            sock.close()
            last = e
    raise last


class _PinnedHTTP(http.client.HTTPConnection):
    def connect(self):
        self.sock = _public_socket(self.host, self.port, self.timeout)


class _PinnedHTTPS(http.client.HTTPSConnection):
    def connect(self):
        self.sock = self._context.wrap_socket(_public_socket(self.host, self.port, self.timeout),
                                              server_hostname=self.host)


class _PinnedHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_PinnedHTTP, req)


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_PinnedHTTPS, req, context=self._context)


class _PublicOnlyRedirects(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to a public address: a link could bounce to localhost or cloud metadata."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not Client._public_host(newurl):
            raise urllib.error.URLError(f"redirect to non-public address refused: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def safe_query(text: str) -> str:
    """The reference as sent to a search API: links lose their user name, password, query and fragment
    ("?token=...", "user:pw@"), non-web links ("file:///Users/...") are dropped, and the length is capped."""
    def clean(m: re.Match) -> str:
        try:
            u = urllib.parse.urlsplit(m.group(0) if "://" in m.group(0) else "http://" + m.group(0))
        except ValueError:
            return " "
        host = u.hostname or ""
        private = host == "localhost" or host.endswith((".local", ".internal", ".lan", ".localhost")) or (
            re.fullmatch(r"[\d.]+|[0-9a-f:]+", host) is not None and not _is_public(host))
        return f" {host} " if u.scheme in ("http", "https") and host and not private else " "
    text = re.sub(r"\bmailto:\S+|(?<![\w.+:/-])[\w.+-]+@[\w.-]+", " ", text)  # e-mail addresses never leave, "bob@localhost" too
    text = re.sub(r"(?<!\S)[?&#][^\s=]*=\S*", " ", text)  # a loose query "?token=..." left after a DOI
    # links keep only their host: a path can hold a capability token (Overleaf /read/…, Drive /d/…, ;jsessionid)
    text = re.sub(r"\b[a-zA-Z][a-zA-Z0-9+.-]{1,15}://[^\s<>\"]+|\bwww\.[^\s<>\"]+"
                  r"|(?i:\b(?!10\.\d)(?:[\w-]+\.)+[a-z0-9]{2,}(?::\d+)?(?=[/?#])[^\s<>\"]*)"  # "drive.google.com/d/…"
                  r"|\blocalhost(?::\d+)?[^\s<>\"]*|\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?(?=[/?#])[^\s<>\"]*", clean, text)
    # a DOI keeps no query, fragment or session: "10.1234/x?token=..." sends "10.1234/x"
    text = re.sub(r"\b(10\.\d{4,9}/[^\s?#&]+?)(?:[?#&]\S*|;(?:jsessionid|sid|session|token)\S*)(?=\s|$)", r"\1", text, flags=re.I)
    return " ".join(text.split())[:700]


class _ApiRedirects(_PublicOnlyRedirects):
    """Redirects of the index APIs: public addresses only, and an API key never follows to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, to = urllib.parse.urlsplit(req.full_url), urllib.parse.urlsplit(newurl)
        if old.scheme == "https" and to.scheme != "https":
            raise urllib.error.URLError(f"redirect from https to {to.scheme} refused: {newurl}")
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and (to.scheme, to.hostname, to.port) != (old.scheme, old.hostname, old.port):
            for h in ("Authorization", "X-api-key"):
                new.remove_header(h)
            ua = new.get_header("User-agent")
            if ua and " mailto:" in ua:
                new.add_header("User-agent", ua.split(" mailto:")[0])
        return new


_API = urllib.request.build_opener(_ApiRedirects)


class LookupError_(Exception):
    """Network failed after retries; the reference is reported as UNCHECKED, never as fake."""


class RateLimited(LookupError_):
    """The service asked us to wait longer than is reasonable inside one run (e.g. a daily budget)."""


class Client:
    def __init__(self, cache_dir: str | Path | None = None, mailto: str | None = None,
                 timeout: float = 20.0, retries: int = 3):
        from .config import load
        settings = load()  # environment variables, then the file `refmark setup` writes
        self.mailto = mailto or settings["mailto"]
        self.openalex_key = settings["openalex_key"]
        # Semantic Scholar refuses most requests without a key; with a free key it adds computer science and
        # medicine coverage. The key goes in a header, never in a URL, so it never reaches the cache or logs.
        self.s2_key = settings["s2_key"]
        self.s2_off = not self.s2_key
        self.timeout = timeout
        self.retries = retries
        ua = f"refmark/{__version__} (+https://github.com/Zeusmma/refmark)"
        self.headers = {"User-Agent": ua, "Accept": "application/json"}
        self.openalex_off = False
        self.arxiv_off = False  # set when arXiv keeps refusing (rate limit, outage): skipped for the rest of the run
        self.openlibrary_off = False  # same for Open Library, the last-resort source for books
        self._arxiv_lock = threading.Lock()
        # Crossref allows 1 concurrent request in the public pool, 3 in the polite pool (mailto)
        self._crossref_slots = threading.BoundedSemaphore(3 if self.mailto else 1)
        self._arxiv_next = 0.0
        self.warnings: list[str] = []
        self._lock = threading.Lock()
        self._cache: dict[str, object] = {}
        self._cache_path = None
        if cache_dir is not False:
            base = Path(cache_dir) if cache_dir else Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "refmark"
            self._cache_path = base / "http-cache.json"
            try:
                self._cache = json.loads(self._cache_path.read_text("utf-8"))
            except (OSError, ValueError):
                self._cache = {}
            if not isinstance(self._cache, dict):  # a damaged cache file must not stop a run
                self._cache = {}
            now = time.time()  # expired answers are dropped: a retraction or a newly indexed paper must show up
            self._cache = {u: e for u, e in self._cache.items() if isinstance(e, dict) and "d" in e
                           and isinstance(e.get("t"), (int, float))
                           and now - e["t"] < (MISS_TTL if e.get("d") == _MISS else HIT_TTL)}

    # --- http -------------------------------------------------------------
    def get_json(self, url: str) -> dict | None:
        with self._lock:
            if url in self._cache:
                hit = self._cache[url]["d"]  # type: ignore[index]
                return None if hit == _MISS else hit  # type: ignore[return-value]
        delay = 1.0
        for attempt in range(self.retries + 1):
            headers = dict(self.headers)
            if self.mailto and url.startswith(CROSSREF):  # opt-in polite pool: Crossref only, never other hosts
                headers["User-Agent"] += f" mailto:{self.mailto}"
            if self.openalex_key and url.startswith(OPENALEX):
                headers["Authorization"] = f"Bearer {self.openalex_key}"
            if self.s2_key and url.startswith(S2):
                headers["x-api-key"] = self.s2_key
            req = urllib.request.Request(url, headers=headers)
            slot = self._crossref_slots if url.startswith(CROSSREF) else None
            try:
                if slot:
                    slot.acquire()
                try:
                    with _API.open(req, timeout=self.timeout) as r:
                        data = json.loads(r.read().decode("utf-8"))
                finally:
                    if slot:
                        slot.release()
                if not isinstance(data, dict):  # every API we call answers with an object
                    raise LookupError_(f"unexpected {type(data).__name__} JSON from {url}")
                self._remember(url, data)
                return data
            except urllib.error.HTTPError as e:
                if e.code in (400, 404, 410):
                    self._remember(url, _MISS)
                    return None
                if e.code in (401, 403) and (url.startswith(S2) or url.startswith(OPENALEX)) and \
                        (self.s2_key if url.startswith(S2) else self.openalex_key):
                    raise LookupError_("the API key was rejected; run refmark setup to correct it") from e
                if e.code == 429 and attempt == self.retries:
                    raise RateLimited(f"still rate limited after {self.retries} retries by "
                                      f"{urllib.parse.urlsplit(url).netloc}") from e
                if e.code not in (429, 500, 502, 503, 504) or attempt == self.retries:
                    raise LookupError_(f"HTTP {e.code} for {url}") from e
                retry_after = e.headers.get("Retry-After") if e.headers else None
                wait = float(retry_after) if retry_after and re.fullmatch(r"[0-9]{1,6}", retry_after) else delay
                if e.code != 429:
                    wait = min(wait, 5)  # a 5xx outage: retry soon, do not stall the run
                if e.code == 429 and (wait > 60 or url.startswith(OPENALEX) or url.startswith(S2)):
                    # a spent daily budget: one note and on with the other sources, never minutes of waiting
                    raise RateLimited(f"rate limited for {_duration(wait)} by {urllib.parse.urlsplit(url).netloc}") from e
            except NET_ERRORS as e:
                if attempt == self.retries:
                    # a bad header (a key with a line break) puts the key into the message: never show it
                    why = "invalid request header (check your API key)" if isinstance(e, ValueError) else f"{type(e).__name__}: {e}"
                    raise LookupError_(f"{why} for {url}") from e
                wait = delay
            time.sleep(min(wait, 60))  # waits over 60 s were turned into RateLimited above
            delay *= 2
        raise LookupError_(url)  # pragma: no cover

    def _remember(self, url: str, data: object) -> None:
        with self._lock:
            self._cache[url] = {"t": time.time(), "d": data}

    def save_cache(self) -> None:
        if not self._cache_path:
            return
        try:
            self._cache_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)  # it holds your reference list
            try:  # merge entries another refmark run saved meanwhile instead of overwriting them
                on_disk = json.loads(self._cache_path.read_text("utf-8"))
            except (OSError, ValueError):
                on_disk = {}
            with self._lock:
                if isinstance(on_disk, dict):
                    on_disk.update(self._cache)
                    self._cache = on_disk
                blob = json.dumps(self._cache)
            import tempfile
            fd, tmp = tempfile.mkstemp(prefix=".http-cache.", suffix=".tmp", dir=self._cache_path.parent)  # 0600, new
            tmp = Path(tmp)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(blob)
            tmp.replace(self._cache_path)
        except OSError:
            pass  # cache is an optimisation only

    @staticmethod
    def _public_host(url: str) -> bool:
        """Refuse links to localhost, private networks and cloud metadata addresses (a crafted .docx could aim there)."""
        try:
            parts = urllib.parse.urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.hostname:
                return False
            infos = socket.getaddrinfo(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80))
            return all(_is_public(i[4][0]) for i in infos)
        except (OSError, ValueError, UnicodeError):
            return False

    def url_alive(self, url: str, deadline: float = 15.0) -> bool | None:
        """True/False if the server answered, None if it could not be reached, is not a public address, or took
        longer than `deadline` seconds in all (a server that trickles its answer must not stall the run)."""
        box: list = [None]
        worker = threading.Thread(target=lambda: box.__setitem__(0, self._url_alive(url)), daemon=True)
        worker.start()  # a daemon thread: a server that never stops trickling cannot keep refmark from exiting
        worker.join(deadline)
        return None if worker.is_alive() else box[0]

    def _url_alive(self, url: str) -> bool | None:
        if not self._public_host(url):
            return None
        opener = urllib.request.build_opener(_PublicOnlyRedirects, _PinnedHTTPHandler, _PinnedHTTPSHandler,
                                             urllib.request.ProxyHandler({}))  # no proxy: the pin must hold
        for method in ("HEAD", "GET"):
            req = urllib.request.Request(url, method=method, headers={"User-Agent": self.headers["User-Agent"]})
            try:
                with opener.open(req, timeout=self.timeout) as r:
                    return r.status < 400
            except urllib.error.HTTPError as e:
                if method == "HEAD" and e.code in (403, 405, 501):
                    continue  # many sites refuse HEAD
                return e.code < 400
            except NET_ERRORS:
                if method == "GET":
                    return None
        return None

    # --- OpenAlex ---------------------------------------------------------
    def _warn(self, msg: str) -> None:
        with self._lock:
            self.warnings.append(msg)

    def _oa(self, path: str, params: dict | None = None) -> dict | None:
        if self.openalex_off:
            return None
        params = dict(params or {})
        params["select"] = OA_FIELDS
        q = "?" + urllib.parse.urlencode(params)
        try:
            # the key goes in a header so it never lands in the on-disk cache keys
            return self.get_json(f"{OPENALEX}{path}{q}")
        except LookupError_ as e:
            # OpenAlex is a secondary source: its free daily budget is shared per IP, so on a rate limit or
            # outage carry on with Crossref, DataCite, arXiv and Open Library instead of failing the reference
            with self._lock:  # several worker threads can hit the limit at once; warn once
                if self.openalex_off:
                    return None
                self.openalex_off = True
            self._warn(f"OpenAlex skipped for this run ({e}). A free key (run refmark setup, or set OPENALEX_API_KEY) "
                       "gives you your own budget: https://help.openalex.org/api/authentication/")
            return None

    @staticmethod
    def _from_openalex(r: dict) -> Work:
        authors = []
        for a in r.get("authorships") or []:
            name = ((a.get("author") or {}).get("display_name") or "").strip()
            if name:
                authors.append(family(name))
        doi = (r.get("doi") or "").replace("https://doi.org/", "") or None
        venue = (((r.get("primary_location") or {}).get("source") or {}).get("display_name"))
        return Work("openalex", r.get("title") or r.get("display_name") or "", year_of(r.get("publication_year")),
                    authors, doi.lower() if doi else None, venue, bool(r.get("is_retracted")))

    def openalex_doi(self, doi: str) -> Work | None:
        r = self._oa(f"/works/doi:{urllib.parse.quote(doi, safe='/():;')}")
        return self._from_openalex(r) if r else None

    def openalex_search(self, query: str, n: int = 5) -> list[Work]:
        query = safe_query(query)
        r = self._oa("/works", {"search": query[:300], "per_page": n})
        if not r:
            return []
        return [self._from_openalex(x) for x in (r or {}).get("results") or []]

    # --- DataCite (arXiv, Zenodo, datasets: DOIs Crossref does not hold) ---
    def datacite_doi(self, doi: str) -> Work | None:
        r = self.get_json(f"https://api.datacite.org/dois/{urllib.parse.quote(doi, safe='/():;')}")
        data = (r or {}).get("data")
        a = data.get("attributes") if isinstance(data, dict) else None
        if not a:
            return None
        title = ((a.get("titles") or [{}])[0]).get("title") or ""
        authors = [c.get("familyName") or (c.get("name") if c.get("nameType") == "Organizational"
                                            else family(c.get("name") or "")) for c in a.get("creators") or []]
        year = a.get("publicationYear")
        return Work("datacite", title, year_of(year), [x for x in authors if x],
                    (a.get("doi") or doi).lower(), a.get("publisher") if isinstance(a.get("publisher"), str) else None)

    # --- arXiv (preprints and ML conference papers that have no Crossref DOI) ---
    def arxiv_search(self, title: str, n: int = 5) -> list[Work]:
        title = safe_query(title)
        words = re.findall(r"[^\W_]+", title)[:20]
        if len(words) < 2:
            return []
        q = urllib.parse.urlencode({"search_query": "ti:\"" + " ".join(words) + "\"", "max_results": n})
        return self._arxiv_query(f"https://export.arxiv.org/api/query?{q}")

    def arxiv_by_id(self, aid: str) -> Work | None:
        """The arXiv record itself: it carries the first and the latest version year, both citable."""
        hits = self._arxiv_query("https://export.arxiv.org/api/query?" + urllib.parse.urlencode({"id_list": aid}))
        return next((w for w in hits if w.title), None)

    def _arxiv_query(self, url: str) -> list[Work]:
        with self._lock:
            entry = self._cache.get(url)
        hit = entry["d"] if isinstance(entry, dict) else None
        if hit is None:
            with self._arxiv_lock:  # arXiv asks for at most one request every 3 seconds
                if self.arxiv_off:
                    return []
                try:
                    hit = self._parse_arxiv(self._arxiv_get(url))
                except (LookupError_, ET.ParseError) as e:
                    # a secondary source, like OpenAlex: carry on without it instead of failing the reference
                    self.arxiv_off = True
                    self._warn(f"arXiv skipped for the rest of this run ({e})")
                    return []
            self._remember(url, hit)
        if not isinstance(hit, list):
            return []
        fields = Work.__dataclass_fields__  # an old or edited cache entry may carry other keys
        return [Work(**{k: v for k, v in w.items() if k in fields}) for w in hit
                if isinstance(w, dict) and isinstance(w.get("title"), str)]

    def _arxiv_get(self, url: str) -> str:
        """One request, spaced 3 s from the last; one retry after a 429/503 (arXiv throttles bursts)."""
        for attempt in range(2):
            wait = self._arxiv_next - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            try:
                req = urllib.request.Request(url, headers={"User-Agent": self.headers["User-Agent"]})
                with _API.open(req, timeout=self.timeout) as r:
                    return r.read().decode("utf-8")
            except urllib.error.HTTPError as e:
                if e.code not in (429, 503) or attempt:
                    raise LookupError_(f"arXiv: {e}") from e
                ra = e.headers.get("Retry-After") if e.headers else None
                self._arxiv_next = time.monotonic() + min(float(ra) if ra and re.fullmatch(r"[0-9]{1,6}", ra) else 10.0, 30.0)
                continue
            except NET_ERRORS as e:
                raise LookupError_(f"arXiv: {e}") from e
            finally:
                self._arxiv_next = max(self._arxiv_next, time.monotonic() + 3.0)
        raise LookupError_("arXiv: no answer")

    @staticmethod
    def _parse_arxiv(body: str) -> list[dict]:
        ns = {"a": "http://www.w3.org/2005/Atom"}
        out = []
        for e in ET.fromstring(body).findall("a:entry", ns):
            title = " ".join((e.findtext("a:title", "", ns) or "").split())
            year = (e.findtext("a:published", "", ns) or "")[:4]
            updated = (e.findtext("a:updated", "", ns) or "")[:4]  # a later version is cited with its own year
            authors = [family(a.findtext("a:name", "", ns) or "") for a in e.findall("a:author", ns)]
            raw_id = e.findtext("a:id", "", ns) or ""
            if "/abs/" not in raw_id:
                continue  # arXiv reports a bad query as an entry titled "Error"
            aid = raw_id.rsplit("/abs/", 1)[-1]
            aid = re.sub(r"v\d+$", "", aid)
            other = [int(updated)] if updated.isdigit() and updated != year else []
            out.append(Work("arxiv", title, int(year) if year.isdigit() else None, [a for a in authors if a],
                            f"10.48550/arxiv.{aid}" if aid else None, other_years=other).to_dict())
        return out

    # --- Semantic Scholar (optional, needs SEMANTIC_SCHOLAR_API_KEY) -------
    def s2_search(self, title: str, n: int = 5) -> list[Work]:
        title = safe_query(title)
        if self.s2_off or not title.strip():
            return []
        q = urllib.parse.urlencode({"query": title[:300], "limit": n,
                                    "fields": "title,year,authors,externalIds,venue,publicationVenue"})
        try:
            r = self.get_json(f"{S2}/paper/search?{q}")
        except LookupError_ as e:
            with self._lock:
                if self.s2_off:
                    return []
                self.s2_off = True
            self._warn(f"Semantic Scholar skipped for the rest of this run ({e})")
            return []
        out = []
        for d in (r or {}).get("data") or []:
            if not isinstance(d, dict) or not isinstance(d.get("title"), str):
                continue
            authors = [family(a.get("name") or "") for a in d.get("authors") or [] if isinstance(a, dict)]
            doi = ((d.get("externalIds") or {}).get("DOI") or "").lower() or None
            out.append(Work("semanticscholar", d["title"], year_of(d.get("year")), [a for a in authors if a], doi,
                            d.get("venue") or None))
        return out

    # --- Open Library (books) ---------------------------------------------
    def openlibrary_search(self, title: str, n: int = 5) -> list[Work]:
        title = safe_query(title)
        q = urllib.parse.urlencode({"title": title[:200], "limit": n,
                                    "fields": "title,subtitle,author_name,first_publish_year"})
        if self.openlibrary_off:
            return []
        try:
            r = self.get_json(f"https://openlibrary.org/search.json?{q}")
        except LookupError_ as e:  # after get_json's retries
            with self._lock:
                if self.openlibrary_off:
                    return []
                self.openlibrary_off = True
            self._warn(f"Open Library skipped for the rest of this run ({e})")
            return []
        out = []
        for d in (r or {}).get("docs") or []:
            t = d.get("title") or ""
            if d.get("subtitle"):
                t = f"{t}: {d['subtitle']}"
            # organisations stay whole ("Institute of Electrical and Electronics Engineers")
            authors = [a.strip().rstrip(".") if len(a.split()) >= 4 else family(a)
                       for a in d.get("author_name") or [] if isinstance(a, str) and a.strip()]
            out.append(Work("openlibrary", t, year_of(d.get("first_publish_year")), authors))
        return out

    # --- Crossref ---------------------------------------------------------
    @staticmethod
    def _from_crossref(m: dict) -> Work:
        title = " ".join(m.get("title") or [])
        sub = " ".join(m.get("subtitle") or [])
        if sub and sub.casefold() not in title.casefold():  # Crossref keeps subtitles in their own field
            title = f"{title}: {sub}"
        def y(k):
            parts = ((m.get(k) or {}).get("date-parts") or [[None]])[0]
            return year_of(parts[0]) if parts else None
        # issued/print/online are all publication years; "created" is the DOI deposit date (can be decades
        # later for digitised papers), so it is only a last resort and never an alternative
        years = [v for v in (y("issued"), y("published-print"), y("published-online")) if v]
        year = years[0] if years else y("created")
        created = y("created")
        if year and created and 0 < year - created <= 3:
            years.append(created)  # DOI deposited at online-first, before the print issue (common at Elsevier)
        authors = [a.get("family") or a.get("name") or "" for a in m.get("author") or []]  # "name" = group author
        given = [a.get("given") or "" for a in m.get("author") or []]
        updates = []
        for u in m.get("updated-by") or []:
            item = [(u.get("type") or "").lower(), (u.get("DOI") or "").lower()]
            if item[0] and item not in updates:
                updates.append(item)
        retracted = title.upper().startswith("RETRACTED") or any(t in RETRACTION_TYPES for t, _ in updates)
        venue = " ".join(m.get("container-title") or []) or None
        return Work("crossref", title, year, [a for a in authors if a], (m.get("DOI") or "").lower() or None,
                    venue, retracted, [g for a, g in zip(authors, given) if a], sorted(set(years) - {year}),
                    updates)

    def _cr(self, path: str, params: dict | None = None) -> dict | None:
        params = dict(params or {})
        q = ("?" + urllib.parse.urlencode(params)) if params else ""
        return self.get_json(f"{CROSSREF}{path}{q}")

    def crossref_doi(self, doi: str) -> Work | None:
        r = self._cr(f"/works/{urllib.parse.quote(doi, safe='/():;')}")
        return self._from_crossref(r["message"]) if r and isinstance(r.get("message"), dict) else None

    def crossref_search(self, query: str, n: int = 5) -> list[Work]:
        query = safe_query(query)
        r = self._cr("/works", {"query.bibliographic": query[:500], "rows": n,
                                "select": "DOI,title,subtitle,issued,published-print,published-online,created,author,updated-by,container-title"})
        return [self._from_crossref(x) for x in ((r or {}).get("message") or {}).get("items") or []]
