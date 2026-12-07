# -*- coding: utf-8 -*-
"""Клиент демо-режима rec.maglan.ru (без зависимостей от Kodi)."""
import json
import os
import re
import ssl
import urllib.request as ur
from http.cookiejar import MozillaCookieJar, Cookie
from urllib.parse import urljoin, urlencode, urlparse, quote

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")

PAGE_SIZE = 3

DEMO_FALLBACKS = ["demo", "demo/", "demo.html", "account/demo.html",
                  "login/demo.html", "site/demo.html"]


class MaglanError(Exception):
    pass


class MaglanClient(object):
    def __init__(self, base_url, profile_dir, demo_url="", page_param="page",
                 log=None, session_id=""):
        self.base = base_url.rstrip("/") + "/"
        self.demo_url = demo_url.strip()
        self.page_param = page_param or "page"
        self.log = log or (lambda *a: None)
        self.cookie_file = os.path.join(profile_dir, "cookies.txt")
        self.jar = MozillaCookieJar(self.cookie_file)
        if os.path.exists(self.cookie_file):
            try:
                self.jar.load(ignore_discard=True, ignore_expires=True)
            except Exception as e:  # noqa
                self.log("cookie load failed: %s" % e)
        ctx = ssl.create_default_context()
        self.session_id = (session_id or "").strip()
        self.opener = ur.build_opener(ur.HTTPCookieProcessor(self.jar),
                                      ur.HTTPSHandler(context=ctx))

    # ---------------------------------------------------------------- HTTP
    def _get(self, url, ajax=False, referer=None):
        headers = {"User-Agent": UA, "Accept-Language": "ru,en;q=0.8",
                   "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                   "Upgrade-Insecure-Requests": "1"}
        if ajax:
            headers["X-Requested-With"] = "XMLHttpRequest"
            headers["Accept"] = "application/json, text/javascript, */*; q=0.01"
        if referer:
            headers["Referer"] = referer
        req = ur.Request(url, headers=headers)
        with self.opener.open(req, timeout=20) as r:
            raw = r.read()
            final = r.geturl()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("cp1251", "replace")
        return text, final

    def _save(self):
        try:
            self.jar.save(ignore_discard=True, ignore_expires=True)
        except Exception as e:  # noqa
            self.log("cookie save failed: %s" % e)

    def cookie_header(self, url):
        host = urlparse(url).hostname or ""
        pairs = []
        for c in self.jar:
            d = c.domain.lstrip(".")
            if host == d or host.endswith("." + d):
                pairs.append("%s=%s" % (c.name, c.value))
        return "; ".join(pairs)

    def kodi_headers(self, url):
        """Суффикс '|...' для Kodi (заголовки для воспроизведения/картинок)."""
        h = {"User-Agent": UA, "Referer": self.base}
        ck = self.cookie_header(url)
        if ck:
            h["Cookie"] = ck
        return "|" + "&".join("%s=%s" % (k, quote(v, safe="")) for k, v in h.items())

    # --------------------------------------------------------------- login
    @staticmethod
    def has_cameras(text):
        return bool(re.search(r"['\"]cameras['\"]\s*:\s*\[", text))

    def view_url(self, page=1):
        url = urljoin(self.base, "account/view.html")
        if page and page > 1:
            url += "?" + urlencode({self.page_param: page})
        return url

    def _set_session(self, sid):
        host = urlparse(self.base).hostname
        self.jar.clear(host, "/", "PHPSESSIDFPST") if any(
            c.name == "PHPSESSIDFPST" and c.domain == host for c in self.jar) else None
        self.jar.set_cookie(Cookie(0, "PHPSESSIDFPST", sid, None, False, host, True,
                                   False, "/", True, False, None, True, None, None, {}))

    @staticmethod
    def _find_demo_links(html, base):
        """Ищет адрес входа в демо: ссылки, кнопки, onclick, формы, строки в JS."""
        out = []
        skip = (".js", ".css", ".png", ".jpg", ".jpeg", ".svg", ".gif", ".ico", ".woff", ".woff2")
        # 1) любые вхождения demo/Демо и URL-подобные строки рядом
        for m in re.finditer(r"demo|демо", html, re.I):
            win = html[max(0, m.start() - 250): m.end() + 250]
            for u in re.findall(r"[\"'(]((?:https?:)?//[^\"'\s)<>]+|/[A-Za-z0-9_\-./?=&%#]+)[\"')]", win):
                if u.lower().split("?")[0].endswith(skip):
                    continue
                full = urljoin(base, u)
                if full not in out:
                    out.append(full)
        # приоритет: те, где в адресе есть demo
        out.sort(key=lambda u: 0 if "demo" in u.lower() else 1)
        return out

    @staticmethod
    def _forms(html, base, only_demo=True):
        forms = []
        for m in re.finditer(r"<form\b([^>]*)>(.*?)</form>", html, re.I | re.S):
            attrs, body = m.group(1), m.group(2)
            if only_demo and not re.search(r"demo|демо", attrs + body, re.I):
                continue
            action = re.search(r"action\s*=\s*[\"']([^\"']*)[\"']", attrs, re.I)
            method = re.search(r"method\s*=\s*[\"']([^\"']*)[\"']", attrs, re.I)
            data = {}
            for im in re.finditer(r"<input\b([^>]*)>", body, re.I):
                a = im.group(1)
                n = re.search(r"name\s*=\s*[\"']([^\"']+)[\"']", a, re.I)
                v = re.search(r"value\s*=\s*[\"']([^\"']*)[\"']", a, re.I)
                if n:
                    data[n.group(1)] = v.group(1) if v else ""
            forms.append((urljoin(base, action.group(1) if action else ""),
                          data, (method.group(1) if method else "get").lower()))
        return forms

    @staticmethod
    def _next_urls(text, base):
        """Клиентские переходы: meta refresh, location=..., ссылки на account/."""
        out = []

        def add(u):
            u = u.replace("\\/", "/")
            if u and not u.startswith(("#", "javascript:", "mailto:")):
                full = urljoin(base, u)
                if full not in out:
                    out.append(full)
        for m in re.finditer(r"http-equiv\s*=\s*[\"']?refresh[^>]*?url\s*=\s*([^\"'>\s]+)", text, re.I):
            add(m.group(1))
        for m in re.finditer(r"location(?:\.href)?\s*=\s*[\"']([^\"']+)[\"']", text):
            add(m.group(1))
        for m in re.finditer(r"location\.(?:replace|assign)\(\s*[\"']([^\"']+)[\"']", text):
            add(m.group(1))
        for m in re.finditer(r"[\"'](/account/[^\"'\s]*)[\"']", text):
            add(m.group(1))
        return out

    def _diag(self, tag, url, final, text):
        snippet = re.sub(r"\s+", " ", re.sub(r"<style.*?</style>", "", text, flags=re.S | re.I))[:700]
        names = ",".join(sorted(set(c.name for c in self.jar)))
        self.log("%s GET %s -> %s, %d bytes, cookies=[%s], head=%r"
                 % (tag, url, final, len(text), names, snippet))
        for m in list(re.finditer(r"\$\.(?:post|ajax|get)\(|fetch\(|XMLHttpRequest|location\s*=|location\.href",
                                  text))[:6]:
            self.log("%s js: %r" % (tag, re.sub(r"\s+", " ", text[max(0, m.start() - 80): m.end() + 220])))

    def _submit(self, url, data, method):
        if method == "post":
            body = urlencode(data).encode()
            req = ur.Request(url, data=body, headers={
                "User-Agent": UA, "Referer": self.base,
                "Content-Type": "application/x-www-form-urlencoded"})
            with self.opener.open(req, timeout=20) as r:
                r.read()
        else:
            self._get(url + ("&" if "?" in url else "?") + urlencode(data), referer=self.base)

    def _check_view(self, referer):
        text, final = self._get(self.view_url(1), referer=referer)
        ok = self.has_cameras(text)
        if not ok:
            self._diag("view.html", self.view_url(1), final, text)
        return ok

    def login(self):
        """Заходит в демо-режим. Возвращает True при успехе."""
        if self.session_id:
            self._set_session(self.session_id)
            try:
                if self._check_view(self.base):
                    self._save()
                    self.log("session cookie ok")
                    return True
            except Exception as e:  # noqa
                self.log("session cookie failed: %s" % e)

        candidates, forms, html = [], [], ""
        if self.demo_url:
            candidates.append(urljoin(self.base, self.demo_url))
        try:
            html, _ = self._get(self.base)
            candidates += self._find_demo_links(html, self.base)
            forms = self._forms(html, self.base, True)
            self.log("landing %d bytes, demo candidates: %s, forms: %s"
                     % (len(html), candidates, forms))
            for m in list(re.finditer(r"demo|демо", html, re.I))[:6]:
                self.log("landing ctx: %r" % html[max(0, m.start() - 120): m.end() + 120])
        except Exception as e:  # noqa
            self.log("landing failed: %s" % e)
        candidates += [urljoin(self.base, p) for p in DEMO_FALLBACKS]

        for action, data, method in forms:
            try:
                self.log("try demo form: %s %s %s" % (method, action, data))
                self._submit(action, data, method)
                if self._check_view(self.base):
                    self._save()
                    return True
            except Exception as e:  # noqa
                self.log("demo form failed: %s" % e)

        seen = set()
        for url in candidates:
            if url in seen:
                continue
            seen.add(url)
            try:
                text, final = self._get(url, referer=self.base)
                if "demo" in url.lower() or not text:
                    self._diag("entry", url, final, text)
                if self.has_cameras(text) or self._check_view(url):
                    self._save()
                    self.log("demo ok via %s" % url)
                    return True
                if "demo" not in url.lower():
                    continue
                # идём дальше по клиентским переходам и формам со страницы входа
                for nxt in self._next_urls(text, final)[:6]:
                    if nxt in seen:
                        continue
                    seen.add(nxt)
                    t2, f2 = self._get(nxt, referer=final)
                    self._diag("next", nxt, f2, t2)
                    if self.has_cameras(t2) or self._check_view(f2):
                        self._save()
                        self.log("demo ok via %s -> %s" % (url, nxt))
                        return True
                if len(text) < 30000:
                    for action, data, method in self._forms(text, final, False):
                        self.log("try form on demo page: %s %s %s" % (method, action, data))
                        self._submit(action, data, method)
                        if self._check_view(final):
                            self._save()
                            return True
            except Exception as e:  # noqa
                self.log("demo entry %s failed: %s" % (url, e))
        return False

    # ------------------------------------------------------------- cameras
    @staticmethod
    def parse_cameras(text):
        m = re.search(r"['\"]cameras['\"]\s*:\s*", text)
        if not m:
            return [], 0
        try:
            cams, _ = json.JSONDecoder().raw_decode(text[m.end():])
        except ValueError:
            return [], 0
        total = 0
        mc = re.search(r"cameraCount\s*:\s*(\d+)", text)
        if mc:
            total = int(mc.group(1))
        return cams, total

    def _page_json(self, page):
        url = urljoin(self.base, "account/default/cameras") + "?" + urlencode(
            {"page": page, "searchText": "", "pageSize": PAGE_SIZE})
        text, final = self._get(url, ajax=True, referer=self.view_url(1))
        try:
            data = json.loads(text)
        except ValueError:
            self._diag("cameras.json", url, final, text)
            raise
        if not (isinstance(data, dict) and isinstance(data.get("cameras"), list)):
            self._diag("cameras.json", url, final, text)
        cams = data.get("cameras") if isinstance(data, dict) else None
        if not isinstance(cams, list):
            raise ValueError("no cameras in json")
        return cams

    def get_page(self, page):
        for attempt in (1, 2):
            cams = None
            try:
                cams = self._page_json(page)
            except Exception as e:  # noqa
                self.log("json page %s failed: %s" % (page, e))
            if cams is None:
                try:
                    text, _ = self._get(self.view_url(page), referer=self.base)
                    if self.has_cameras(text):
                        cams, _ = self.parse_cameras(text)
                except Exception as e:  # noqa
                    self.log("html page %s failed: %s" % (page, e))
            if cams is not None:
                self._save()
                return cams
            if attempt == 1 and not self.login():
                break
        raise MaglanError("login")

    # -------------------------------------------------------------- stream
    @staticmethod
    def _walk(obj, out):
        if isinstance(obj, dict):
            for k, v in obj.items():
                MaglanClient._walk(v, out)
        elif isinstance(obj, list):
            for v in obj:
                MaglanClient._walk(v, out)
        elif isinstance(obj, str):
            out.append(obj)

    @staticmethod
    def pick_stream(text, base):
        """Выбирает URL потока из ответа url.html (JSON или текст)."""
        strings = []
        try:
            MaglanClient._walk(json.loads(text), strings)
        except ValueError:
            strings = re.findall(r"(?:https?|rtmp|rtsp)://[^\s\"'<>\\]+", text)
            if not strings and text.strip():
                strings = [text.strip()]
        best, best_score = None, 0
        for s in strings:
            s = s.strip().replace("\\/", "/")
            low = s.lower()
            if low.startswith(("ws://", "wss://")):
                continue  # Kodi не умеет flv поверх WebSocket
            if not (low.startswith(("http://", "https://", "rtmp://", "rtsp://", "//", "/"))):
                continue
            path = low.split("?")[0]
            if path.endswith(".flv") or "/flv" in path:
                score = 5
            elif path.endswith(".m3u8"):
                score = 4
            elif path.endswith((".mp4", ".ts")):
                score = 3
            elif "mjpeg" in low or "mjpg" in low:
                score = 2
            elif low.startswith(("http", "rtmp", "rtsp", "//")):
                score = 1
            else:
                score = 0
            if score > best_score:
                best, best_score = s, score
        if best:
            if best.startswith("//"):
                best = "https:" + best
            elif best.startswith("/"):
                best = urljoin(base, best)
        return best

    def resolve(self, camera, fmt="flv"):
        """Возвращает (url, ошибка). fmt: 'flv' или 'hls'."""
        params = {"time": "", "timeZoneOffset": 0, "format": "hls",
                  "isSingleCamera": 0, "speed_mul": 1}
        req_url = urljoin(self.base, camera["TranslationURLRequest"]) + "?" + urlencode(params)
        text, _ = self._get(req_url, ajax=True, referer=self.view_url(1))
        self.log("url.html response: %s" % text[:1500])
        try:
            js = json.loads(text)
        except ValueError:
            js = None
        if isinstance(js, dict) and "URL" in js:
            u = str(js["URL"])
            if js.get("Status") is True and u.startswith("http"):
                if fmt == "hls":
                    # как в плеере сайта: rtsp -> hls + /playlist.m3u8
                    u = u.replace("rtsp", "hls", 1) + "/playlist.m3u8"
                return u, None
            return None, u  # код ошибки сервера (CAMERA_TARIFF_ERROR и т.п.)
        return self.pick_stream(text, self.base), None

    def resolve_id(self, cam_id, fmt="flv"):
        """Адрес потока по ID камеры (страница не нужна). Один повтор после входа."""
        cam = {"TranslationURLRequest": "account/camera/%s/url.html" % cam_id}
        url, err = None, None
        for attempt in (1, 2):
            try:
                url, err = self.resolve(cam, fmt)
            except Exception as e:  # noqa
                self.log("resolve failed: %s" % e)
                url, err = None, None
            if url:
                self._save()
                return url, None
            if attempt == 1 and not self.login():
                raise MaglanError("login")
        return None, err

    def thumb(self, camera):
        return urljoin(self.base, camera["CameraScreenshotURL"])
