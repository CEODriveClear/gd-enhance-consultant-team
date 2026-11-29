"""Find published business inboxes on supplied public company sites."""

from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from http.client import HTTPSConnection, HTTPException
import ipaddress
import json
import re
import socket
from urllib.parse import unquote, urlencode, urljoin, urlsplit, urlunsplit

AGENT = "GDEnhanceContactFinder"
CONTACT_WORDS = {"contact", "contact-us", "about", "about-us", "team", "locations", "support"}
ROLES = {"info", "contact", "hello", "sales", "office", "reception", "service", "support",
         "estimates", "quotes", "bookings", "appointments", "marketing", "business", "inquiries",
         "enquiries", "team", "admin", "customerservice"}
EMAIL = re.compile(r"(?<![\w.+-])([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63})(?![\w@-])")
SKIP_TAGS = {"script", "style", "template", "noscript"}
HOSTNAME = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+")
BLOCKED_SUFFIXES = (".local", ".localhost", ".internal", ".invalid", ".test", ".example", ".onion")
REDIRECTS = {301, 302, 303, 307, 308}


class DiscoveryError(ValueError):
    pass


def normal_url(raw):
    if "://" not in raw:
        raw = "https://" + raw
    url = urlsplit(raw)
    host = url.hostname or ""
    if (url.scheme != "https" or not HOSTNAME.fullmatch(host) or len(host) > 253
            or not re.search(r"\.[a-z][a-z0-9-]+$", host) or host.endswith(BLOCKED_SUFFIXES)
            or url.username or url.password or url.port not in (None, 443)):
        raise DiscoveryError("Enter a public company website using HTTPS.")
    return urlunsplit(("https", host, url.path or "/", "", ""))


def site_host(url):
    return urlsplit(url).hostname.removeprefix("www.")


def within_site(host, domain):
    return host == domain or host.endswith("." + domain)


def target(data):
    urls = []
    for lineno, line in enumerate(data.splitlines(), 1):
        line = line.strip()
        if line:
            try:
                url = normal_url(line)
            except ValueError as exc:
                raise DiscoveryError(f"Website on line {lineno} is invalid. Enter public HTTPS company sites.") from exc
            if url not in urls:
                urls.append(url)
    if not 1 <= len(urls) <= 5:
        raise DiscoveryError("Enter between one and five public company websites per scan.")
    return urls


def public_ips(host):
    try:
        addresses = list(dict.fromkeys(x[4][0] for x in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)))
    except socket.gaierror as exc:
        raise DiscoveryError("The website hostname did not resolve.") from exc
    def allowed(address):
        ip = ipaddress.ip_address(address)
        return ip.is_global and not (ip.is_multicast or ip.is_reserved)
    if not addresses or not all(allowed(address) for address in addresses):
        raise DiscoveryError("The website did not resolve exclusively to public addresses.")
    return addresses


def fetch(url, limit=650_000):
    parsed = urlsplit(url)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    addresses = public_ips(parsed.hostname)
    for address in addresses[:2]:
        connection = HTTPSConnection(parsed.hostname, 443, timeout=4)
        # Connect to the validated address while TLS still checks the original hostname.
        connection._create_connection = lambda _, timeout, source: socket.create_connection(
            (address, 443), timeout, source)
        try:
            connection.request("GET", path, headers={"User-Agent": AGENT, "Accept-Encoding": "identity"})
            response = connection.getresponse()
            status = response.status
            headers = dict((key.lower(), value) for key, value in response.getheaders())
            if status != 200:
                return status, headers, b""
            if headers.get("content-encoding", "identity").lower() != "identity":
                raise DiscoveryError("The site returned an unsupported encoding.")
            body = response.read(limit + 1)
            if len(body) > limit:
                raise DiscoveryError("The page exceeds the scan size limit.")
            return status, headers, body
        except (HTTPException, OSError):
            continue
        finally:
            connection.close()
    raise DiscoveryError("The public server could not be reached.")


def robots_for(start):
    """Apply wildcard and product-specific allow/disallow rules conservatively."""
    parsed = urlsplit(start)
    url = f"https://{parsed.hostname}/robots.txt"
    for _ in range(4):
        status, headers, body = fetch(url, 512_000)
        if status not in REDIRECTS:
            break
        destination = normal_url(urljoin(url, headers.get("location", "")))
        if site_host(destination) != site_host(start):
            raise DiscoveryError("The crawl policy redirects to a different website.")
        url = destination
    if status in (404, 410):
        return lambda _: True
    if status != 200:
        raise DiscoveryError("The site's crawl rules could not be read.")

    groups = []
    agents, rules = [], []
    for raw in body.decode("utf-8-sig", "replace").splitlines():
        name, sep, value = raw.split("#", 1)[0].partition(":")
        if not sep:
            continue
        name, value = name.strip().lower(), value.strip()
        if name == "user-agent":
            if rules:
                groups.append((agents, rules))
                agents, rules = [], []
            agents.append(value.lower())
        elif name in {"allow", "disallow"} and agents and value:
            rules.append((name == "allow", value))
    groups.append((agents, rules))
    matching = [entry for a, entries in groups
                if "*" in a or any(x and x != "*" and x in AGENT.lower() for x in a)
                for entry in entries]
    def permitted(path):
        matches = []
        for allow, value in matching:
            trailing = value.endswith("$")
            pattern = value[:-1] if trailing else value + "*"
            # Robots uses only * and a terminal $ as operators.
            regular = re.escape(pattern).replace(r"\*", ".*")
            if re.fullmatch(regular, path) or re.fullmatch(regular, unquote(path)):
                matches.append((len(value.rstrip("$").replace("*", "")), allow))
        return max(matches, default=(0, True))[1]
    return permitted


class ContactPage(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.emails = set()
        self.links = set()
        self.skip = []

    def handle_starttag(self, tag, pairs):
        attrs = dict(pairs)
        if tag in SKIP_TAGS:
            self.skip.append(tag)
        if self.skip or tag != "a" or "hidden" in attrs:
            return
        href = attrs.get("href") or ""
        if href.lower().startswith("mailto:"):
            self.emails.update(x.lower() for x in EMAIL.findall(unquote(href[7:].split("?", 1)[0])))
        elif href and not href.startswith("#"):
            try:
                path = urlsplit(href).path.lower().rstrip("/")
            except ValueError:
                return
            if path.rsplit("/", 1)[-1].split(".", 1)[0] in CONTACT_WORDS:
                self.links.add(href)

    def handle_endtag(self, tag):
        if self.skip and self.skip[-1] == tag:
            self.skip.pop()

    def handle_data(self, data):
        if not self.skip:
            self.emails.update(x.lower() for x in EMAIL.findall(data))


def get_page(url, domain, policies):
    for _ in range(4):
        parsed = urlsplit(url)
        if parsed.hostname not in policies:
            policies[parsed.hostname] = robots_for(url)
        if not policies[parsed.hostname](parsed.path):
            raise DiscoveryError("The website disallows crawling this path.")
        status, headers, body = fetch(url)
        if status in REDIRECTS:
            destination = normal_url(urljoin(url, headers.get("location", "")))
            if site_host(destination) != domain:
                raise DiscoveryError("The page redirects to a different company website.")
            url = destination
            continue
        if status != 200 or "text/html" not in headers.get("content-type", ""):
            raise DiscoveryError("No public HTML page was available.")
        parser = ContactPage()
        parser.feed(body.decode("utf-8", "replace"))
        return url, parser
    raise DiscoveryError("The website redirected too many times.")


def domain_mail_status(domain):
    path = "/resolve?" + urlencode({"name": domain, "type": "MX"})
    try:
        status, _, body = fetch("https://dns.google" + path, 40_000)
        if status != 200:
            return "DNS check unavailable"
        data = json.loads(body)
        if data.get("Status") == 3:
            return "Domain does not exist"
        if data.get("Status") != 0:
            return "DNS check unavailable"
        targets = [entry["data"].split()[-1] for entry in data.get("Answer", [])
                   if entry.get("type") == 15 and entry.get("data")]
        if targets == ["."]:
            return "Domain rejects email"
        if any(name != "." for name in targets):
            return "MX present"
        return "No MX found"
    except (ValueError, TypeError, KeyError, IndexError):
        return "DNS check unavailable"


def inspect_site(start, include_named):
    domain = site_host(start)
    policies, seen = {}, set()
    queue = [start]
    if urlsplit(start).path != "/":
        queue.append(f"https://{urlsplit(start).hostname}/")
    addresses, note = {}, ""
    while queue and len(seen) < 4:
        url = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        try:
            source, page = get_page(url, domain, policies)
        except ValueError as exc:
            if not note:
                note = str(exc)
            continue
        for email in sorted(page.emails):
            local, host = email.split("@", 1)
            role = local.lower() in ROLES
            if len(email) <= 254 and within_site(host, domain) and (role or include_named):
                addresses.setdefault(email, {"email": email, "source": source, "role_inbox": role})
        for link in sorted(page.links)[:40]:
            try:
                dest = normal_url(urljoin(source, link))
                if site_host(dest) == domain and dest not in seen and dest not in queue:
                    queue.append(dest)
            except ValueError:
                continue
    return list(addresses.values()), {"site": start, "status": "Scanned" if addresses else note or "No matching public emails"}


def discover(urls, include_named, lookup_existing):
    with ThreadPoolExecutor(max_workers=3) as pool:
        scans = list(pool.map(lambda u: inspect_site(u, include_named), urls))
        unique = {}
        for rows, _ in scans:
            for row in rows:
                unique.setdefault(row["email"], row)
        emails = sorted(unique, key=lambda email: (not unique[email]["role_inbox"], email))[:100]
        domains = sorted({email.rsplit("@", 1)[-1] for email in emails})
        checks = dict(zip(domains, pool.map(domain_mail_status, domains)))
    existing = lookup_existing(emails)
    hits = []
    for email in emails:
        row = unique[email]
        hits.append({**row, "mail_dns": checks[email.rsplit("@", 1)[-1]], "list_status": existing.get(email, "New")})
    priority = {"MX present": 0, "No MX found": 1, "DNS check unavailable": 2, "Domain rejects email": 3,
                "Domain does not exist": 4}
    hits.sort(key=lambda row: (priority[row["mail_dns"]], not row["role_inbox"], row["email"]))
    return {"hits": hits, "sites": [site for _, site in scans]}
