"""Read one public page, connecting directly to the validated address on every hop."""
import ipaddress
import socket
import ssl
import time
from http.client import HTTPConnection, HTTPSConnection
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup
from app.core.errors import AppError


def _read(url):
    uri = httpx.URL(url)
    host = uri.raw_host.decode('ascii')
    if (not host or uri.scheme not in ('http', 'https') or uri.userinfo
            or uri.port is not None or '%' in host or len(str(uri)) > 500):
        raise ValueError
    secure = uri.scheme == 'https'
    port = 443 if secure else 80
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    for entry in addresses:
        ip = ipaddress.ip_address(entry[4][0])
        if (not ip.is_global or ip.is_multicast or ip.is_reserved
                or (ip.version == 6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo))):
            raise ValueError
    conn = (HTTPSConnection if secure else HTTPConnection)(host, port, timeout=6)
    family, kind, proto, _, target = addresses[0]
    deadline = time.monotonic() + 12
    with socket.socket(family, kind, proto) as sock:
        sock.settimeout(6)
        sock.connect(target)
        conn.sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host) if secure else sock
        try:
            conn.request('GET', uri.raw_path.decode('ascii'), headers={
                'User-Agent': 'CampusKnowledge/1.0', 'Accept': 'text/html,text/plain,application/xhtml+xml',
                'Connection': 'close'})
            with conn.getresponse() as res:
                if res.status in (301, 302, 303, 307, 308) and res.getheader('Location'):
                    return urljoin(str(uri), res.getheader('Location')), None
                if res.status != 200 or res.headers.get_content_type() not in (
                        'text/html', 'application/xhtml+xml', 'text/plain'):
                    raise ValueError
                data = bytearray()
                while block := res.read1(65536):
                    data.extend(block)
                    if len(data) > 3 * 1024 * 1024 or time.monotonic() > deadline:
                        raise ValueError
                return None, BeautifulSoup(bytes(data), 'html.parser',
                                            from_encoding=res.headers.get_content_charset())
        finally:
            conn.close()


def preview(url):
    try:
        url = url.strip()
        if '://' not in url:
            url = 'https://' + url
        for _ in range(4):
            redirect, soup = _read(url)
            if not redirect:
                break
            url = redirect
        if soup is None:
            raise ValueError
        host = urlsplit(url).hostname
        heading = soup.find('h1') or soup.title
        title = heading.get_text(' ', strip=True) if heading else host
        for node in soup.select('head,script,style,nav,footer,aside,iframe,noscript,form,template,[hidden]'):
            node.decompose()
        article = soup.select_one('.v_news_content, #vsb_content, .wp_articlecontent, article') or soup.find('main') or soup
        text = article.get_text('\n', strip=True)
        if not text or len(text) > 200000:
            raise ValueError
        return dict(title=(title or host)[:200], source_name=host[:200], source_url=url, content=text)
    except Exception as exc:
        raise AppError(status_code=422, code='PAGE_UNAVAILABLE',
                       message='无法提取正文。请使用可公开访问的网页，或改用上传文件、手动填写。') from exc
