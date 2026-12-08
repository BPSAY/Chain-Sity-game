#!/usr/bin/env python3
"""«Города» — игра против ИИ на Python и Tkinter."""

from __future__ import annotations

import io
import json
import random
import threading
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError:  # Tkinter can be installed separately on some Linux distributions.
    tk = None  # type: ignore[assignment]
    ttk = None  # type: ignore[assignment]

try:
    from PIL import Image, ImageTk
except ImportError:  # Pillow is required only for displaying downloaded thumbnails.
    Image = None  # type: ignore[assignment]
    ImageTk = None  # type: ignore[assignment]


GEONAMES_URL = "https://download.geonames.org/export/dump/cities1000.zip"
IGNORED_ENDINGS = frozenset("ьъы")
DIFFICULTIES = ("Лёгкий", "Средний", "Сложный")
THEMES = ("Светлая", "Тёмная", "Лавандовая")
THEME_PALETTES = {
    "Светлая": {
        "BG": "#f3f6fb", "CARD": "#ffffff", "INK": "#17243a", "MUTED": "#718096",
        "ACCENT": "#3867f4", "GREEN": "#14875a", "RED": "#c83b4b", "ENTRY": "#ffffff",
        "BORDER": "#e4eaf3",
    },
    "Тёмная": {
        "BG": "#131a27", "CARD": "#202b3c", "INK": "#edf2fb", "MUTED": "#a7b3c6",
        "ACCENT": "#91adff", "GREEN": "#6ed5a1", "RED": "#ff8b9a", "ENTRY": "#172131",
        "BORDER": "#344258",
    },
    "Лавандовая": {
        "BG": "#f3efff", "CARD": "#ffffff", "INK": "#31264a", "MUTED": "#756c88",
        "ACCENT": "#7954d8", "GREEN": "#237a60", "RED": "#c04a79", "ENTRY": "#ffffff",
        "BORDER": "#e4def4",
    },
}


@dataclass(frozen=True)
class City:
    geoname_id: str
    name: str
    population: int = 0
    country_code: str = ""
    latitude: float | None = None
    longitude: float | None = None


@dataclass(frozen=True)
class CityDetails:
    summary: str
    description: str
    image_data: bytes | None


def normalize_letter(letter: str) -> str:
    """Считаем «ё» и «е» одной буквой."""
    return "е" if letter.casefold() == "ё" else letter.casefold()


def letters_in(name: str) -> list[tuple[int, str]]:
    return [(i, normalize_letter(char)) for i, char in enumerate(name) if char.isalpha()]


def first_letter(name: str) -> str:
    letters = letters_in(name)
    return letters[0][1] if letters else ""


def last_letter(name: str) -> str:
    letters = letters_in(name)
    while len(letters) > 1 and letters[-1][1] in IGNORED_ENDINGS:
        letters.pop()
    return letters[-1][1] if letters else ""


def city_key(name: str) -> str:
    # casefold makes lookups case-insensitive, so e.g. "москва" and "МОСКВА" match.
    return " ".join(name.strip().casefold().replace("ё", "е").split())


def has_only_russian_letters(name: str) -> bool:
    letters = [char.casefold() for char in name if char.isalpha()]
    return bool(letters) and all("а" <= char <= "я" or char == "ё" for char in letters)


def contains_non_russian_letter(name: str) -> bool:
    return any(
        char.isalpha() and not ("а" <= char.casefold() <= "я" or char.casefold() == "ё")
        for char in name
    )


def load_cities() -> tuple[dict[str, City], dict[str, City]]:
    """Загружает GeoNames в память. Ключи — названия, значения — уникальные города."""
    request = urllib.request.Request(
        GEONAMES_URL,
        headers={"User-Agent": "GorodaTkinter/1.0 (city-chain game)"},
    )
    with urllib.request.urlopen(request, timeout=35) as response:
        archive = response.read()

    aliases: dict[str, City] = {}
    unique_cities: dict[str, City] = {}
    with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
        data_file = next((name for name in zipped.namelist() if name.endswith(".txt")), None)
        if data_file is None:
            raise ValueError("В архиве GeoNames не найден файл с городами.")
        with zipped.open(data_file) as source:
            for raw_line in source:
                fields = raw_line.decode("utf-8", errors="replace").rstrip("\r\n").split("\t")
                if len(fields) < 4:
                    continue
                geoname_id = fields[0]
                country_code = fields[8] if len(fields) > 8 else ""
                try:
                    population = int(fields[14]) if len(fields) > 14 and fields[14] else 0
                except ValueError:
                    population = 0
                try:
                    latitude = float(fields[4])
                    longitude = float(fields[5])
                except (ValueError, IndexError):
                    latitude = longitude = None
                names = [fields[1], *fields[3].split(",")]
                for candidate in names:
                    name = candidate.strip()
                    if not name or not has_only_russian_letters(name) or not first_letter(name):
                        continue
                    city = City(geoname_id, name, population, country_code, latitude, longitude)
                    aliases.setdefault(city_key(name), city)
                    # Keep just one display name per GeoNames ID for AI moves.
                    unique_cities.setdefault(geoname_id, city)

    if not aliases:
        raise ValueError("Источник загрузился, но русскоязычные названия городов не найдены.")
    return aliases, unique_cities


def available_cities(
    unique_cities: dict[str, City], used_ids: set[str], required_letter: str = ""
) -> list[City]:
    """Все ещё не использованные города, подходящие к требуемой букве."""
    return [
        city for city_id, city in unique_cities.items()
        if city_id not in used_ids
        and (not required_letter or first_letter(city.name) == required_letter)
    ]


def choose_ai_city(
    unique_cities: dict[str, City], used_ids: set[str], required_letter: str, difficulty: str
) -> City | None:
    """Лёгкий играет случайно, средний оставляет больше ходов, сложный — меньше."""
    options = available_cities(unique_cities, used_ids, required_letter)
    if not options:
        return None
    if difficulty == "Лёгкий":
        return random.choice(options)

    # Count outgoing options once. The old per-candidate full scan made this
    # quadratic, which could freeze the UI when the larger cities1000 list was used.
    starts_count: dict[str, int] = {}
    for city_id, city in unique_cities.items():
        if city_id in used_ids:
            continue
        start = first_letter(city.name)
        starts_count[start] = starts_count.get(start, 0) + 1

    ranked: list[tuple[int, City]] = []
    for city in options:
        start = first_letter(city.name)
        outgoing = last_letter(city.name)
        # This city is itself in the remaining list, but will be consumed by the move.
        replies = starts_count.get(outgoing, 0) - int(start == outgoing)
        ranked.append((replies, city))

    if difficulty == "Сложный":
        best_score = min(score for score, _city in ranked)
    else:
        best_score = max(score for score, _city in ranked)
    best_moves = [city for score, city in ranked if score == best_score]
    return random.choice(best_moves)


class CitiesGame:
    BG = "#f3f6fb"
    CARD = "#ffffff"
    INK = "#17243a"
    MUTED = "#718096"
    ACCENT = "#3867f4"
    GREEN = "#14875a"
    RED = "#c83b4b"

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Города")
        self.root.geometry("700x900")
        self.root.minsize(560, 720)
        self.current_theme = "Светлая"
        self._set_palette(self.current_theme)
        self.root.configure(bg=self.BG)

        self.cities: dict[str, City] = {}
        self.unique_cities: dict[str, City] = {}
        self.used_ids: set[str] = set()
        self.history: list[tuple[str, str]] = []
        self.current_city = ""
        self.turn = 0  # 0 — player, 1 — AI
        self.scores = [0, 0]
        self.loading = True
        self.finished = False
        self.ai_pending = False
        self.ai_job: str | None = None
        self.fact_token = 0
        self.current_photo = None

        self._style()
        self._build_ui()
        self._set_play_controls(False)
        threading.Thread(target=self._load_data, daemon=True).start()

    def _set_palette(self, name: str) -> None:
        self.current_theme = name
        for key, value in THEME_PALETTES[name].items():
            setattr(self, key, value)

    def _style(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("TEntry", padding=(14, 14), font=("TkDefaultFont", 16),
                        fieldbackground=self.ENTRY, foreground=self.INK)
        style.configure("TButton", font=("TkDefaultFont", 11, "bold"), padding=(12, 11),
                        background=self.CARD, foreground=self.INK)
        style.map("TButton", background=[("active", self.ACCENT)],
                  foreground=[("active", self.CARD)])
        style.configure("TCombobox", padding=6, font=("TkDefaultFont", 11),
                        fieldbackground=self.CARD, background=self.CARD, foreground=self.INK)
        style.configure("Vertical.TScrollbar", background=self.CARD, troughcolor=self.BG)

    def _change_theme(self, _event: object | None = None) -> None:
        selected = self.theme_name.get()
        if selected == self.current_theme:
            return
        old = {key: getattr(self, key) for key in THEME_PALETTES[selected]}
        self._set_palette(selected)
        self.root.configure(bg=self.BG)
        self._style()

        foregrounds = {
            old["INK"]: self.INK,
            old["MUTED"]: self.MUTED,
            old["ACCENT"]: self.ACCENT,
            old["GREEN"]: self.GREEN,
            old["RED"]: self.RED,
        }

        def recolor(widget: tk.Widget) -> None:
            if isinstance(widget, tk.Frame):
                background = widget.cget("bg")
                if background == old["BG"]:
                    widget.configure(bg=self.BG)
                elif background == old["CARD"]:
                    widget.configure(bg=self.CARD)
                if widget in (self.card, self.history_frame):
                    widget.configure(highlightbackground=self.BORDER)
            elif isinstance(widget, tk.Label):
                background = widget.cget("bg")
                if background == old["BG"]:
                    widget.configure(bg=self.BG)
                elif background == old["CARD"]:
                    widget.configure(bg=self.CARD)
                widget.configure(fg=foregrounds.get(widget.cget("fg"), widget.cget("fg")))
            elif isinstance(widget, tk.Listbox):
                widget.configure(
                    bg=self.CARD, fg=self.INK, selectbackground=self.ACCENT,
                    selectforeground=self.CARD,
                    highlightbackground=self.BORDER,
                )
            for child in widget.winfo_children():
                recolor(child)

        recolor(self.main)

    def _build_ui(self) -> None:
        self.main = tk.Frame(self.root, bg=self.BG, padx=34, pady=24)
        self.main.pack(fill="both", expand=True)

        tk.Label(self.main, text="СЫГРАЙ ПРОТИВ КОМПЬЮТЕРА", bg=self.BG, fg=self.ACCENT,
                 font=("TkDefaultFont", 10, "bold")).pack(anchor="center")
        tk.Label(self.main, text="Города", bg=self.BG, fg=self.INK,
                 font=("TkDefaultFont", 30, "bold")).pack(pady=(4, 10))

        difficulty_row = tk.Frame(self.main, bg=self.BG)
        difficulty_row.pack(pady=(0, 16))
        tk.Label(difficulty_row, text="Сложность ИИ", bg=self.BG, fg=self.MUTED,
                 font=("TkDefaultFont", 10, "bold")).pack(side="left", padx=(0, 10))
        self.difficulty = tk.StringVar(value="Средний")
        self.difficulty_box = ttk.Combobox(
            difficulty_row, textvariable=self.difficulty, values=DIFFICULTIES,
            state="readonly", width=12,
        )
        self.difficulty_box.pack(side="left")
        tk.Label(difficulty_row, text="Тема", bg=self.BG, fg=self.MUTED,
                 font=("TkDefaultFont", 10, "bold")).pack(side="left", padx=(18, 8))
        self.theme_name = tk.StringVar(value=self.current_theme)
        self.theme_box = ttk.Combobox(
            difficulty_row, textvariable=self.theme_name, values=THEMES,
            state="readonly", width=12,
        )
        self.theme_box.pack(side="left")
        self.theme_box.bind("<<ComboboxSelected>>", self._change_theme)

        self.card = tk.Frame(self.main, bg=self.CARD, padx=24, pady=20,
                             highlightthickness=1, highlightbackground=self.BORDER)
        self.card.pack(fill="x")
        self.card.columnconfigure(0, weight=3)
        self.card.columnconfigure(1, weight=2)
        self.turn_label = tk.Label(self.card, text="Загружаем список городов…", bg=self.CARD,
                                   fg=self.MUTED, font=("TkDefaultFont", 12, "bold"))
        self.turn_label.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.city_line = tk.Frame(self.card, bg=self.CARD)
        self.city_line.grid(row=1, column=0, sticky="w", pady=(10, 4))
        self.city_hint = tk.Label(self.card, text="", bg=self.CARD, fg=self.MUTED,
                                  font=("TkDefaultFont", 11), wraplength=330, justify="left")
        self.city_hint.grid(row=2, column=0, sticky="w", pady=(0, 6))
        self.details_label = tk.Label(
            self.card, text="", bg=self.CARD, fg=self.MUTED, wraplength=330,
            font=("TkDefaultFont", 9), justify="left",
        )
        self.details_label.grid(row=3, column=0, sticky="w")
        self.photo_label = tk.Label(
            self.card, text="Фото появится после первого хода", bg=self.CARD, fg=self.MUTED,
            font=("TkDefaultFont", 10), justify="center", wraplength=240,
        )
        self.photo_label.grid(row=1, column=1, rowspan=3, sticky="e", padx=(8, 0), pady=(8, 0))
        self.fact_label = tk.Label(
            self.card, text="Информация о городе появится после первого хода",
            bg=self.CARD, fg=self.MUTED, wraplength=590,
            font=("TkDefaultFont", 10), justify="center",
        )
        self.fact_label.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(10, 0))

        self.score_row = tk.Frame(self.main, bg=self.BG)
        self.score_row.pack(fill="x", pady=(14, 22))
        self.score_labels: list[tk.Label] = []
        for title in ("Вы", "ИИ"):
            item = tk.Frame(self.score_row, bg=self.BG)
            item.pack(side="left", expand=True)
            label = tk.Label(item, text=f"{title}   0", bg=self.BG, fg=self.MUTED,
                             font=("TkDefaultFont", 11, "bold"))
            label.pack()
            self.score_labels.append(label)

        tk.Label(self.main, text="ВАШ ГОРОД", bg=self.BG, fg=self.MUTED,
                 font=("TkDefaultFont", 10, "bold")).pack(anchor="w", pady=(0, 8))
        self.entry = ttk.Entry(self.main, font=("TkDefaultFont", 16))
        self.entry.pack(fill="x")
        self.entry.bind("<Return>", lambda _event: self.submit())

        actions = tk.Frame(self.main, bg=self.BG)
        actions.pack(fill="x", pady=(12, 8))
        actions.columnconfigure(0, weight=1, uniform="actions")
        actions.columnconfigure(1, weight=1, uniform="actions")
        self.submit_button = ttk.Button(actions, text="Сказать город", command=self.submit)
        self.submit_button.grid(row=0, column=0, sticky="ew", padx=(0, 5))
        self.hint_button = ttk.Button(actions, text="Подсказка", command=self.show_hint)
        self.hint_button.grid(row=0, column=1, sticky="ew", padx=(5, 0))

        self.history_title = tk.Label(self.main, text="НАЗВАННЫЕ ГОРОДА", bg=self.BG, fg=self.MUTED,
                                      font=("TkDefaultFont", 10, "bold"))
        self.history_title.pack(anchor="w", pady=(8, 6))
        self.history_frame = tk.Frame(self.main, bg=self.CARD,
                                      highlightthickness=1, highlightbackground=self.BORDER)
        self.history_frame.pack(fill="both", expand=True)
        self.history_list = tk.Listbox(
            self.history_frame, height=6, bg=self.CARD, fg=self.INK,
            selectbackground=self.ACCENT, selectforeground=self.CARD,
            activestyle="none", borderwidth=0, highlightthickness=0,
            font=("TkDefaultFont", 11),
        )
        self.history_scroll = ttk.Scrollbar(
            self.history_frame, orient="vertical", command=self.history_list.yview,
        )
        self.history_list.configure(yscrollcommand=self.history_scroll.set)
        self.history_list.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=6)
        self.history_scroll.pack(side="right", fill="y", padx=(2, 4), pady=4)

        self.hint_label = tk.Label(self.main, text="", bg=self.BG, fg=self.ACCENT,
                                   font=("TkDefaultFont", 10, "bold"), wraplength=520)
        self.hint_label.pack(fill="x", pady=(4, 2))
        self.message = tk.Label(self.main, text="Подключаемся к GeoNames…", bg=self.BG,
                               fg=self.MUTED, wraplength=520, font=("TkDefaultFont", 11),
                               justify="center", height=2)
        self.message.pack(fill="x", pady=(4, 0))

        bottom = tk.Frame(self.main, bg=self.BG)
        bottom.pack(side="bottom", fill="x", pady=(16, 0))
        self.restart_button = ttk.Button(bottom, text="Новая игра", command=self.new_game)
        self.restart_button.pack(side="left")
        tk.Label(bottom, text="Города: GeoNames · фото и справка: Википедия", bg=self.BG, fg=self.MUTED,
                 font=("TkDefaultFont", 9)).pack(side="right", pady=8)

    def _set_play_controls(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        self.entry.configure(state=state)
        self.submit_button.configure(state=state)
        self.hint_button.configure(state=state)

    def _load_data(self) -> None:
        try:
            cities, unique_cities = load_cities()
        except Exception as exc:
            self.root.after(0, lambda error=str(exc): self._load_failed(error))
        else:
            self.root.after(0, lambda: self._load_succeeded(cities, unique_cities))

    def _load_failed(self, error: str) -> None:
        self.loading = True
        self._set_play_controls(False)
        self.turn_label.configure(text="Не удалось загрузить города")
        self.city_hint.configure(text="Для игры нужно подключение к интернету")
        self.message.configure(text=f"Проверьте интернет и перезапустите игру.\n{error}", fg=self.RED)

    def _load_succeeded(self, cities: dict[str, City], unique_cities: dict[str, City]) -> None:
        self.cities = cities
        self.unique_cities = unique_cities
        self.loading = False
        self._set_play_controls(True)
        self._render_turn()
        self.message.configure(text=f"Готово: {len(unique_cities):,} уникальных городов. Ваш ход!",
                               fg=self.GREEN)
        self.entry.focus_set()

    def _render_turn(self) -> None:
        for child in self.city_line.winfo_children():
            child.destroy()
        if self.finished:
            self.turn_label.configure(text="ИГРА ОКОНЧЕНА")
        elif self.ai_pending or self.turn == 1:
            self.turn_label.configure(text="ХОД ИИ")
        else:
            self.turn_label.configure(text="ВАШ ХОД")

        self.score_labels[0].configure(text=f"Вы   {self.scores[0]}", fg=self.ACCENT if self.turn == 0 else self.MUTED)
        self.score_labels[1].configure(text=f"ИИ   {self.scores[1]}", fg=self.ACCENT if self.turn == 1 else self.MUTED)
        if not self.current_city:
            self.city_hint.configure(text="Первый ход — ваш, назовите любой город")
            tk.Label(self.city_line, text="Назовите первый город", bg=self.CARD,
                     fg=self.MUTED, font=("TkDefaultFont", 20, "bold")).pack()
            return

        self.city_hint.configure(text="Следующий город начинается с подсвеченной буквы")
        letters = letters_in(self.current_city)
        while len(letters) > 1 and letters[-1][1] in IGNORED_ENDINGS:
            letters.pop()
        active_index = letters[-1][0] if letters else -1
        for index, char in enumerate(self.current_city):
            tk.Label(self.city_line, text=char, bg=self.CARD,
                     fg=self.ACCENT if index == active_index else self.INK,
                     font=("TkDefaultFont", 25, "bold")).pack(side="left")

    def _available(self, letter: str) -> list[City]:
        return available_cities(self.unique_cities, self.used_ids, letter)

    def _request_city_details(self, city: City) -> None:
        self.fact_token += 1
        token = self.fact_token
        self.current_photo = None
        self.photo_label.configure(image="", text="Загружаем фото города…")
        self.fact_label.configure(text=f"Ищем информацию о городе {city.name}…")
        self.details_label.configure(text=self._format_city_metadata(city))
        threading.Thread(
            target=self._fetch_city_details, args=(city, token), daemon=True,
        ).start()

    @staticmethod
    def _format_city_metadata(city: City) -> str:
        parts = []
        if city.country_code:
            parts.append(f"Страна: {city.country_code}")
        if city.population:
            population = f"{city.population:,}".replace(",", " ")
            parts.append(f"Население: около {population}")
        if city.latitude is not None and city.longitude is not None:
            parts.append(f"Координаты: {city.latitude:.3f}, {city.longitude:.3f}")
        return "   •   ".join(parts)

    def _fetch_city_details(self, city: City, token: int) -> None:
        summary = ""
        description = ""
        image_data = None
        try:
            title = urllib.parse.quote(city.name.replace(" ", "_"), safe="")
            request = urllib.request.Request(
                f"https://ru.wikipedia.org/api/rest_v1/page/summary/{title}",
                headers={"User-Agent": "ChainSityTkGame/1.0 (https://github.com/BPSAY/Chain-Sity-game)"},
            )
            with urllib.request.urlopen(request, timeout=8) as response:
                payload = json.loads(response.read().decode("utf-8"))
            summary = " ".join(str(payload.get("extract") or "").split())
            description = " ".join(str(payload.get("description") or "").split())
            if len(summary) > 460:
                summary = summary[:457].rsplit(" ", 1)[0] + "…"

            image_info = payload.get("thumbnail") or payload.get("originalimage") or {}
            thumbnail = image_info.get("source", "")
            thumbnail_url = urllib.parse.urlsplit(thumbnail)
            if (thumbnail_url.scheme == "https"
                    and thumbnail_url.hostname in {"upload.wikimedia.org", "commons.wikimedia.org"}):
                image_request = urllib.request.Request(
                    thumbnail, headers={"User-Agent": "ChainSityTkGame/1.0"},
                )
                with urllib.request.urlopen(image_request, timeout=8) as response:
                    image_data = response.read(4_000_001)
                if len(image_data) > 4_000_000:
                    image_data = None
        except Exception:
            pass

        if not summary:
            if city.population:
                population = f"{city.population:,}".replace(",", " ")
                summary = f"По данным GeoNames, население города — около {population} человек."
            else:
                summary = "Краткая справка для этого города пока недоступна."

        details = CityDetails(summary, description, image_data)
        try:
            self.root.after(0, lambda: self._show_city_details(token, details))
        except Exception:
            pass

    def _show_city_details(self, token: int, details: CityDetails) -> None:
        if token != self.fact_token:
            return
        self.fact_label.configure(text=f"{details.description} — {details.summary}" if details.description
                                  else details.summary)
        if details.image_data and Image is not None and ImageTk is not None:
            try:
                with Image.open(io.BytesIO(details.image_data)) as source:
                    image = source.convert("RGB")
                    image.thumbnail((240, 160))
                self.current_photo = ImageTk.PhotoImage(image, master=self.root)
                self.photo_label.configure(image=self.current_photo, text="")
            except Exception:
                self.photo_label.configure(image="", text="Не удалось показать фото города")
                self.current_photo = None
        elif not details.image_data:
            self.photo_label.configure(image="", text="Фото для этого города не найдено")
        elif Image is None or ImageTk is None:
            self.photo_label.configure(image="", text="Для показа фото установите Pillow (pip install Pillow)")

    def submit(self) -> None:
        if self.loading or self.finished or self.ai_pending or self.turn != 0:
            return
        entered = self.entry.get().strip()
        if not entered:
            self._show_message("Введите название города.", self.RED)
            return
        if contains_non_russian_letter(entered):
            self._show_message("Введите название, используя только русские буквы.", self.RED)
            return

        city = self.cities.get(city_key(entered))
        if city is None:
            self._show_message("Такого названия нет в загруженном списке GeoNames.", self.RED)
            return
        if city.geoname_id in self.used_ids:
            self._show_message("Этот город уже называли. Повторы и варианты названия запрещены.", self.RED)
            return
        if self.current_city and first_letter(city.name) != last_letter(self.current_city):
            required = last_letter(self.current_city).upper()
            self._show_message(f"Нужно назвать город на букву «{required}».", self.RED)
            return

        self.entry.delete(0, "end")
        self.hint_label.configure(text="")
        self._play_city(city, player=0)

    def _play_city(self, city: City, player: int) -> None:
        self.used_ids.add(city.geoname_id)
        self.current_city = city.name
        self.history.append(("Вы" if player == 0 else "ИИ", city.name))
        self.history_list.insert("end", f"{len(self.history)}. {self.history[-1][0]}: {city.name}")
        self.history_list.see("end")
        self.scores[player] += 1
        self.turn = 1 - player
        self._render_turn()
        self._request_city_details(city)

        next_letter = last_letter(self.current_city)
        if not self._available(next_letter):
            winner = "Вы выиграли!" if player == 0 else "ИИ выиграл!"
            loser = "ИИ" if player == 0 else "У вас"
            self._finish(winner, f"{loser} больше не может назвать город на «{next_letter.upper()}».")
            return

        if self.turn == 1:
            self.ai_pending = True
            self._set_play_controls(False)
            self._render_turn()
            self._show_message("ИИ подбирает ответ…", self.MUTED)
            self.ai_job = self.root.after(650, self._ai_turn)
        else:
            self._set_play_controls(True)
            self.entry.focus_set()
            self._show_message(f"Ваш ход: нужен город на «{next_letter.upper()}».", self.GREEN)

    def _ai_turn(self) -> None:
        self.ai_job = None
        if self.finished:
            return
        required = last_letter(self.current_city)
        city = choose_ai_city(
            self.unique_cities, self.used_ids, required, self.difficulty.get()
        )
        self.ai_pending = False
        if city is None:
            self.turn = 0
            self._finish("Вы выиграли!", "ИИ не нашёл подходящего города.")
            return
        self._play_city(city, player=1)

    def show_hint(self) -> None:
        if self.loading or self.finished or self.ai_pending or self.turn != 0:
            return
        required = last_letter(self.current_city) if self.current_city else ""
        options = self._available(required)
        if not options:
            self.hint_label.configure(text="Подходящих городов больше нет.", fg=self.RED)
            return
        suggestion = random.choice(options)
        self.entry.delete(0, "end")
        self.entry.insert(0, suggestion.name)
        self.entry.focus_set()
        self.entry.icursor("end")
        self.hint_label.configure(
            text=f"Подсказка вставлена в поле: «{suggestion.name}». Нажмите «Сказать город».",
            fg=self.ACCENT,
        )

    def _finish(self, title: str, detail: str) -> None:
        self.finished = True
        self.ai_pending = False
        self.turn_label.configure(text="ИГРА ОКОНЧЕНА")
        self._set_play_controls(False)
        self._show_message(f"{title} {detail} Нажмите «Новая игра», чтобы сыграть ещё раз.", self.GREEN)

    def _show_message(self, text: str, color: str) -> None:
        self.message.configure(text=text, fg=color)

    def new_game(self) -> None:
        if self.ai_job is not None:
            try:
                self.root.after_cancel(self.ai_job)
            except tk.TclError:
                pass
            self.ai_job = None
        self.used_ids.clear()
        self.history.clear()
        self.history_list.delete(0, "end")
        self.current_city = ""
        self.turn = 0
        self.scores = [0, 0]
        self.finished = False
        self.ai_pending = False
        self.fact_token += 1
        self.current_photo = None
        self.photo_label.configure(image="", text="Фото появится после первого хода")
        self.details_label.configure(text="")
        self.fact_label.configure(text="Информация о городе появится после первого хода")
        self.entry.delete(0, "end")
        self.hint_label.configure(text="", fg=self.ACCENT)
        self._set_play_controls(not self.loading)
        self._render_turn()
        if not self.loading:
            self._show_message("Новая игра началась. Ваш ход — назовите любой город.", self.MUTED)
            self.entry.focus_set()


def main() -> None:
    if tk is None or ttk is None:
        raise SystemExit("Для окна игры установите Tkinter (в Linux пакет обычно называется python3-tk).")
    root = tk.Tk()
    CitiesGame(root)
    root.mainloop()


if __name__ == "__main__":
    main()
