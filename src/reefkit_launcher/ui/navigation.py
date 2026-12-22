"""Back/forward navigation history (Qt-free, unit tested)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Route:
    page: str  # library | tools | app | settings
    app_id: str | None = None

    @classmethod
    def library(cls) -> Route:
        return cls("library")

    @classmethod
    def settings(cls) -> Route:
        return cls("settings")

    @classmethod
    def tools(cls) -> Route:
        return cls("tools")

    @classmethod
    def app(cls, app_id: str) -> Route:
        return cls("app", app_id)


class History:
    """Browser-like history: visiting a new route drops the forward entries."""

    def __init__(self, start: Route, limit: int = 100) -> None:
        self._entries = [start]
        self._index = 0
        self._limit = limit

    @property
    def current(self) -> Route:
        return self._entries[self._index]

    def can_go_back(self) -> bool:
        return self._index > 0

    def can_go_forward(self) -> bool:
        return self._index < len(self._entries) - 1

    def visit(self, route: Route) -> bool:
        """Returns False (and records nothing) when ``route`` is already the current one."""
        if route == self.current:
            return False
        del self._entries[self._index + 1 :]
        self._entries.append(route)
        if len(self._entries) > self._limit:
            del self._entries[0]
        self._index = len(self._entries) - 1
        return True

    def back(self) -> Route | None:
        if not self.can_go_back():
            return None
        self._index -= 1
        return self.current

    def forward(self) -> Route | None:
        if not self.can_go_forward():
            return None
        self._index += 1
        return self.current

    def forget_app(self, app_id: str) -> None:
        """Drop the pages of an application that left the catalogue, merging the duplicates it leaves."""
        current = self.current
        kept: list[Route] = []
        for route in self._entries:
            if route.app_id == app_id:
                continue
            if kept and kept[-1] == route:
                continue
            kept.append(route)
        self._entries = kept or [Route.library()]
        self._index = self._entries.index(current) if current in self._entries else len(self._entries) - 1
