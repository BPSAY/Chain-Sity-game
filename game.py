#!/usr/bin/env python3
"""Города — небольшая игра для двух игроков на одном компьютере.

Список названий загружается из GeoNames при запуске и хранится только в памяти.
"""

from __future__ import annotations

import io
import random
import threading
import urllib.request
import zipfile

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError:  # Tkinter can be installed separately on some Linux distributions.
    tk = None  # type: ignore[assignment]
    ttk = None  # type: ignore[assignment]


GEONAMES_URL = "https://download.geonames.org/export/dump/cities5000.zip"
IGNORED_ENDINGS = frozenset("ьъы")


def normalize_letter(letter: str) -> str:
    """Treat ё and е as the same letter, как принято в игре."""
    return "е" if letter.casefold() == "ё" else letter.casefold()


def letters_in(name: str) -> list[tuple[int, str]]:
    """Return (position, normalized letter) pairs for a city name."""
    return [(i, normalize_letter(char)) for i, char in enumerate(name) if char.isalpha()]


def first_letter(name: str) -> str:
    letters = letters_in(name)
    return letters[0][1] if letters else ""


def last_letter(name: str) -> str:
    letters = letters_in(name)
    if not letters:
        return ""
    # Ь, Ъ and Ы do not start a city in the usual Russian rules.
    while len(letters) > 1 and letters[-1][1] in IGNORED_ENDINGS:
        letters.pop()
    return letters[-1][1]


def city_key(name: str) -> str:
    return " ".join(name.casefold().replace("ё", "е").split())


def has_cyrillic(name: str) -> bool:
    return any("а" <= char.casefold() <= "я" or char.casefold() == "ё" for char in name)


def load_cities() -> dict[str, str]:
    """Fetch GeoNames' cities with population >= 5,000; keep Russian-script names."""
    request = urllib.request.Request(
        GEONAMES_URL,
        headers={"User-Agent": "GorodaTkinter/1.0 (city-chain game)"},
    )
    with urllib.request.urlopen(request, timeout=35) as response:
        archive = response.read()

    cities: dict[str, str] = {}
    with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
        data_file = next((name for name in zipped.namelist() if name.endswith(".txt")), None)
        if data_file is None:
            raise ValueError("В архиве GeoNames не найден файл с городами.")
        with zipped.open(data_file) as source:
            for raw_line in source:
                fields = raw_line.decode("utf-8", errors="replace").rstrip("\r\n").split("\t")
                if len(fields) < 4:
                    continue
                # GeoNames fields: id, name, ASCII name, comma-separated alternate names...
                names = [fields[1], *fields[3].split(",")]
                for candidate in names:
                    name = candidate.strip()
                    if not name or not has_cyrillic(name) or not first_letter(name):
                        continue
                    key = city_key(name)
                    cities.setdefault(key, name)

    if not cities:
        raise ValueError("Источник загрузился, но русскоязычные названия городов не найдены.")
    return cities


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
        self.root.geometry("620x680")
        self.root.minsize(480, 580)
        self.root.configure(bg=self.BG)

        self.cities: dict[str, str] = {}
        self.used: set[str] = set()
        self.current_city = ""
        self.turn = 0
        self.scores = [0, 0]
        self.loading = True

        self._style()
        self._build_ui()
        self._set_loading(True)
        threading.Thread(target=self._load_data, daemon=True).start()

    def _style(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("TEntry", padding=(14, 14), font=("TkDefaultFont", 16),
                        fieldbackground="#ffffff", foreground=self.INK)
        style.configure("TButton", font=("TkDefaultFont", 12, "bold"), padding=(14, 12))

    def _build_ui(self) -> None:
        self.main = tk.Frame(self.root, bg=self.BG, padx=34, pady=28)
        self.main.pack(fill="both", expand=True)

        tk.Label(self.main, text="ИГРА ДЛЯ ДВОИХ", bg=self.BG, fg=self.ACCENT,
                 font=("TkDefaultFont", 10, "bold")).pack(anchor="center")
        tk.Label(self.main, text="Города", bg=self.BG, fg=self.INK,
                 font=("TkDefaultFont", 30, "bold")).pack(pady=(4, 20))

        self.card = tk.Frame(self.main, bg=self.CARD, padx=24, pady=22,
                             highlightthickness=1, highlightbackground="#e4eaf3")
        self.card.pack(fill="x")

        self.turn_label = tk.Label(self.card, text="Загрузка списка городов…", bg=self.CARD,
                                   fg=self.MUTED, font=("TkDefaultFont", 12, "bold"))
        self.turn_label.pack()
        self.city_line = tk.Frame(self.card, bg=self.CARD)
        self.city_line.pack(pady=(12, 5))
        self.city_hint = tk.Label(self.card, text="Первый игрок может назвать любой город",
                                  bg=self.CARD, fg=self.MUTED, font=("TkDefaultFont", 11))
        self.city_hint.pack()

        self.score_row = tk.Frame(self.main, bg=self.BG)
        self.score_row.pack(fill="x", pady=(16, 24))
        self.score_labels: list[tk.Label] = []
        for player in range(2):
            item = tk.Frame(self.score_row, bg=self.BG)
            item.pack(side="left", expand=True)
            label = tk.Label(item, text=f"Игрок {player + 1}   0", bg=self.BG,
                             fg=self.MUTED, font=("TkDefaultFont", 11, "bold"))
            label.pack()
            self.score_labels.append(label)

        tk.Label(self.main, text="ВАШ ГОРОД", bg=self.BG, fg=self.MUTED,
                 font=("TkDefaultFont", 10, "bold")).pack(anchor="w", pady=(0, 8))
        self.entry = ttk.Entry(self.main, font=("TkDefaultFont", 16))
        self.entry.pack(fill="x")
        self.entry.bind("<Return>", lambda _event: self.submit())
        self.submit_button = ttk.Button(self.main, text="Проверить город", command=self.submit)
        self.submit_button.pack(fill="x", pady=(12, 12))

        self.message = tk.Label(self.main, text="Подключаемся к источнику городов…",
                               bg=self.BG, fg=self.MUTED, wraplength=520,
                               font=("TkDefaultFont", 11), justify="center", height=2)
        self.message.pack(fill="x")

        bottom = tk.Frame(self.main, bg=self.BG)
        bottom.pack(side="bottom", fill="x", pady=(20, 0))
        self.restart_button = ttk.Button(bottom, text="Новая игра", command=self.new_game, state="disabled")
        self.restart_button.pack(side="left")
        tk.Label(bottom, text="Данные: GeoNames · cities5000", bg=self.BG, fg=self.MUTED,
                 font=("TkDefaultFont", 9)).pack(side="right", pady=8)

    def _set_loading(self, loading: bool) -> None:
        self.loading = loading
        state = "disabled" if loading else "normal"
        self.entry.configure(state=state)
        self.submit_button.configure(state=state)
        self.restart_button.configure(state=state)

    def _load_data(self) -> None:
        try:
            cities = load_cities()
        except Exception as exc:  # show network/data errors in the window
            self.root.after(0, lambda error=str(exc): self._load_failed(error))
        else:
            self.root.after(0, lambda: self._load_succeeded(cities))

    def _load_failed(self, error: str) -> None:
        self._set_loading(True)
        self.turn_label.configure(text="Не удалось загрузить города")
        self.city_hint.configure(text="Для игры нужно подключение к интернету")
        self.message.configure(text=f"Проверьте интернет и перезапустите игру.\n{error}", fg=self.RED)

    def _load_succeeded(self, cities: dict[str, str]) -> None:
        self.cities = cities
        self._set_loading(False)
        self.restart_button.configure(state="normal")
        self._render_turn()
        self.message.configure(text=f"Загружено названий: {len(cities):,}. Ходите по очереди.", fg=self.GREEN)
        self.entry.focus_set()

    def _render_turn(self) -> None:
        for child in self.city_line.winfo_children():
            child.destroy()
        self.turn_label.configure(text=f"ХОД ИГРОКА {self.turn + 1}")
        self.score_labels[self.turn].configure(fg=self.ACCENT)
        self.score_labels[1 - self.turn].configure(fg=self.MUTED)
        if not self.current_city:
            self.city_hint.configure(text="Первый игрок может назвать любой город")
            tk.Label(self.city_line, text="Назовите первый город", bg=self.CARD,
                     fg="#a1aec0", font=("TkDefaultFont", 20, "bold")).pack()
        else:
            self.city_hint.configure(text="Следующий город должен начинаться с подсвеченной буквы")
            # Locate the last actionable letter for the visual highlight.
            letters = letters_in(self.current_city)
            while len(letters) > 1 and letters[-1][1] in IGNORED_ENDINGS:
                letters.pop()
            active_index = letters[-1][0] if letters else -1
            for index, char in enumerate(self.current_city):
                tk.Label(self.city_line, text=char, bg=self.CARD,
                         fg=self.ACCENT if index == active_index else self.INK,
                         font=("TkDefaultFont", 25, "bold")).pack(side="left")
        self.score_labels[0].configure(text=f"Игрок 1   {self.scores[0]}")
        self.score_labels[1].configure(text=f"Игрок 2   {self.scores[1]}")

    def submit(self) -> None:
        if self.loading:
            return
        entered = self.entry.get().strip()
        if not entered:
            self._show_message("Введите название города.", self.RED)
            return

        key = city_key(entered)
        known_name = self.cities.get(key)
        if known_name is None:
            self._show_message("Такого названия нет в загруженном списке GeoNames.", self.RED)
            return
        if key in self.used:
            self._show_message("Этот город уже называли. Попробуйте другой.", self.RED)
            return
        if self.current_city and first_letter(known_name) != last_letter(self.current_city):
            required = last_letter(self.current_city).upper()
            self._show_message(f"Нужно назвать город на букву «{required}».", self.RED)
            return

        self.used.add(key)
        self.current_city = known_name
        self.scores[self.turn] += 1
        self.turn = 1 - self.turn
        self.entry.delete(0, "end")
        self._render_turn()
        needed = last_letter(self.current_city).upper()
        self._show_message(f"Отлично! Теперь город на «{needed}».", self.GREEN)

    def _show_message(self, text: str, color: str) -> None:
        self.message.configure(text=text, fg=color)

    def new_game(self) -> None:
        self.used.clear()
        self.current_city = ""
        self.turn = 0
        self.scores = [0, 0]
        self._render_turn()
        self._show_message("Новая игра началась. Игрок 1 называет любой город.", self.MUTED)
        self.entry.delete(0, "end")
        self.entry.focus_set()


def main() -> None:
    if tk is None or ttk is None:
        raise SystemExit("Для окна игры установите Tkinter (в Linux пакет обычно называется python3-tk).")
    root = tk.Tk()
    CitiesGame(root)
    root.mainloop()


if __name__ == "__main__":
    main()
