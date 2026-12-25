"""What agents and the ZorvakOS Settings app do with settings. settings.py knows them."""

from concurrent.futures import ThreadPoolExecutor

from .base import ActionError, Base, system
from .settings import PAGES, RESET, Settings

SETTINGS_APP = "zorvak-settings"
MOST_CHOICES = 30


class SettingsActions(Base):
    def setting_list(self, page: str = "", all_choices: bool = False) -> dict:
        """Read settings with their values and what they can be: one page of the Settings app, or all pages.

        Pages are look, screen, sound, network, power, input, time, apps and system.
        Long lists of choices, such as time zones, are cut unless all_choices is true.
        """
        if page and page not in PAGES:
            raise ActionError(f"There is no page {page!r}, only: {', '.join(PAGES)}")
        settings = Settings()
        found = [s for s in settings.own() if page in ("", s.page)]
        with ThreadPoolExecutor(8) as pool:
            described = list(pool.map(lambda s: s.described(), found))
        if not all_choices:
            _cut_choices(described)
        return {name: {"title": title, "settings": [d for d in described if d["page"] == name], "more": more}
                for name, (title, more) in PAGES.items() if page in ("", name)}  # fmt: skip

    def setting_find(self, query: str, count: int = 10) -> list[dict]:
        """Find settings by words such as "night light" or "double click", with their values and what they can be.

        It searches the Settings app and everything KDE says can be set. Give what you find to setting_change.
        """
        found = [s.described() for s in Settings().search(query)[:count]]
        _cut_choices(found)
        return found

    def setting_change(self, changes: dict[str, str]) -> dict:
        """Change settings by name, several in one call, such as {"volume": "40", "night light": "on"}.

        Names and values are those from setting_find and setting_list. For a
        KDE setting, the value "default" takes your change out. It takes effect
        right away and can be undone.
        """
        settings = Settings()
        # Check all of them first, so that a mistake in one does not leave half done.
        wanted = []
        for name, value in changes.items():
            setting = settings.find(name)
            is_reset = value == RESET and setting.page == "kde"
            wanted.append((setting, value if is_reset else setting.meant(str(value))))
        before = {}
        try:
            for setting, value in wanted:
                old = self._before(settings, setting)
                setting.write(value)
                before = {setting.id: old, **before}  # the last change goes back first
        finally:
            known = {name: old for name, old in before.items() if old is not None}
            if known:
                self._reversible(f"set {', '.join(before)}", "setting_change", changes=known)
        now = Settings()
        return {setting.id: now.find(setting.id).described().get("value", value) for setting, value in wanted}

    @staticmethod
    def _before(settings: Settings, setting) -> str | None:
        if setting.page == "kde":
            file, _, rest = setting.id.partition("/")
            group, _, key = rest.rpartition("/")
            stored = settings.kde(file, group, key)
            return RESET if stored is None else setting.described().get("value")
        value = setting.described().get("value")
        try:
            return setting.meant(value) if value is not None else None
        except ActionError:
            return None  # it had a value that cannot be chosen, so there is no way back to it

    def setting_show(self, page: str = "look") -> dict:
        """Open the ZorvakOS Settings app for the person at the screen, at a page such as sound or network."""
        if page not in [*PAGES, "agents", "memory"]:
            raise ActionError(f"There is no page {page!r}, only: {', '.join(PAGES)}, agents, memory")
        return self._open_in_desktop([SETTINGS_APP, page])

    def network_wifi_list(self) -> list[dict]:
        """List the Wi-Fi networks in reach, strongest first."""
        rows = system("nmcli", "--mode", "multiline", "--terse", "--escape", "no", "--fields",
                      "IN-USE,SSID,SIGNAL,SECURITY", "device", "wifi", "list")  # fmt: skip
        found: dict[str, dict] = {}
        network: dict[str, str] = {}
        for line in rows.splitlines():
            key, _, value = line.partition(":")
            network[key] = value
            if key == "SECURITY":
                one = {"name": network["SSID"], "signal": int(network["SIGNAL"] or 0),
                       "secured": value not in ("", "--"), "connected": network["IN-USE"].strip() == "*"}  # fmt: skip
                known = found.get(one["name"])
                if one["name"] and (known is None or one["connected"] or
                                    (one["signal"] > known["signal"] and not known["connected"])):  # fmt: skip
                    found[one["name"]] = one
        return sorted(found.values(), key=lambda n: (not n["connected"], -n["signal"]))


def _cut_choices(settings: list[dict]) -> None:
    for setting in settings:
        if len(choices := setting.get("choices", [])) > MOST_CHOICES:
            setting["choices"] = [*choices[:MOST_CHOICES], f"and {len(choices) - MOST_CHOICES} more"]
