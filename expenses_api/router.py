"""Простий маршрутизатор: шаблони шляхів на кшталт /v1/expenses/{id}."""
import re


class Route:
    def __init__(self, method, pattern, handler, *, public=False, summary="", kind=None):
        self.method = method
        self.pattern = pattern
        self.handler = handler
        self.public = public          # True = службовий, без ключа
        self.summary = summary
        self.kind = kind or ("service" if public else "main")
        regex = re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", pattern)
        self.regex = re.compile("^" + regex + "$")


class Router:
    def __init__(self):
        self.routes = []

    def add(self, method, pattern, *, public=False, summary="", kind=None):
        def deco(fn):
            self.routes.append(Route(method, pattern, fn, public=public, summary=summary, kind=kind))
            return fn
        return deco

    def match(self, method, path):
        """Повертає (route, params) або (None, allowed_methods)."""
        allowed = []
        for r in self.routes:
            m = r.regex.match(path)
            if m:
                if r.method == method:
                    return r, m.groupdict()
                allowed.append(r.method)
        return None, allowed
