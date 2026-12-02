"""A scrollable weekly appointment grid for the desktop interface."""
import tkinter as tk
from datetime import datetime, time, timedelta
from tkinter import ttk


AVAILABLE = '#136b62'
INK = '#172d35'
MUTED = '#6c7476'
AXIS_WIDTH = 58
ROW_HEIGHT = 64
HEADER_HEIGHT = 52


def group_slots(entries, dates):
    """Keep every doctor's booking state when grouping shared date/time cells."""
    cells = {}
    dates = set(dates)
    for slot, booked in entries:
        if slot.start.date() in dates:
            key = (slot.start.date(), slot.start.time())
            cells.setdefault(key, []).append((slot, booked))
    return cells


def cell_status(entries):
    if not entries:
        return '—', MUTED, '#f5f7f8'
    available = sum(not booked for _, booked in entries)
    booked = len(entries) - available
    if available and booked:
        return f'✓ {available}  × {booked}', AVAILABLE, '#e8f4ef'
    if available:
        return '✓' if available == 1 else f'✓ {available}', AVAILABLE, '#e8f4ef'
    return '×' if booked == 1 else f'× {booked}', '#9b4545', '#f9eded'


class ScheduleGrid(tk.Frame):
    def __init__(self, parent, on_select, on_open):
        super().__init__(parent, bg='white')
        self.on_select = on_select
        self.on_open = on_open
        self.cells = {}
        self.dates = []
        self.times = []
        self.selected = None
        self.column_width = 76
        self.header = tk.Canvas(self, height=HEADER_HEIGHT, bg='white', highlightthickness=0)
        self.body = tk.Canvas(self, bg='white', highlightthickness=1,
                              highlightbackground='#d9e3e5', takefocus=True)
        vertical = ttk.Scrollbar(self, orient='vertical', command=self.body.yview)
        horizontal = ttk.Scrollbar(self, orient='horizontal', command=self.scroll_x)
        self.body.configure(yscrollcommand=vertical.set,
                            xscrollcommand=lambda first, last: self.sync_x(horizontal, first, last))
        self.header.grid(row=0, column=0, sticky='ew')
        self.body.grid(row=1, column=0, sticky='nsew')
        vertical.grid(row=1, column=1, sticky='ns')
        horizontal.grid(row=2, column=0, sticky='ew')
        self.rowconfigure(1, weight=1)
        self.columnconfigure(0, weight=1)
        self.body.bind('<Configure>', lambda _: self.draw())
        self.body.bind('<Button-1>', self.click)
        self.body.bind('<Double-1>', self.open_cell)
        self.body.bind('<Return>', lambda _: self.on_open())
        self.body.bind('<space>', lambda _: self.on_open())
        self.body.bind('<MouseWheel>', self.mousewheel)
        self.body.bind('<Button-4>', lambda _: self.body.yview_scroll(-1, 'units'))
        self.body.bind('<Button-5>', lambda _: self.body.yview_scroll(1, 'units'))
        for key, delta in [('Left', (0, -1)), ('Right', (0, 1)), ('Up', (-1, 0)), ('Down', (1, 0))]:
            self.body.bind('<' + key + '>', lambda _, step=delta: self.move_selection(*step))

    def sync_x(self, scrollbar, first, last):
        scrollbar.set(first, last)
        self.header.xview_moveto(first)

    def scroll_x(self, *args):
        self.body.xview(*args)

    def mousewheel(self, event):
        if event.delta:
            self.body.yview_scroll(-1 if event.delta > 0 else 1, 'units')
        return 'break'

    def set_entries(self, entries, dates):
        self.dates = list(dates)
        self.cells = group_slots(entries, self.dates)
        all_times = [slot.start.time() for slot, _ in entries]
        first, last = (min(all_times), max(all_times)) if all_times else (time(9), time(16, 30))
        cursor = datetime.combine(self.dates[0], first)
        end = datetime.combine(self.dates[0], last)
        self.times = []
        while cursor <= end:
            self.times.append(cursor.time())
            cursor += timedelta(minutes=30)
        if self.selected not in self.cells:
            self.selected = None
        self.draw()

    def selected_entries(self):
        return self.cells.get(self.selected, [])

    def focus_set(self):
        self.body.focus_set()

    def draw(self):
        self.header.delete('all')
        self.body.delete('all')
        if not self.dates:
            return
        self.column_width = max(76, (self.body.winfo_width() - AXIS_WIDTH - 2) / len(self.dates))
        width = AXIS_WIDTH + len(self.dates) * self.column_width
        self.header.configure(scrollregion=(0, 0, width, HEADER_HEIGHT))
        self.body.configure(scrollregion=(0, 0, width, len(self.times) * ROW_HEIGHT))
        self.header.create_text(AXIS_WIDTH / 2, HEADER_HEIGHT / 2, text='Time', fill=MUTED,
                                font=('Segoe UI', 10))
        for col, day in enumerate(self.dates):
            x = AXIS_WIDTH + col * self.column_width
            self.header.create_rectangle(x, 0, x + self.column_width, HEADER_HEIGHT,
                                         fill='#e7eef0', outline='white')
            self.header.create_text(x + self.column_width / 2, HEADER_HEIGHT / 2,
                                    text=day.strftime('%a\n%b %d'), fill=INK,
                                    font=('Segoe UI Semibold', 10), justify='center')
        for row, clock in enumerate(self.times):
            y = row * ROW_HEIGHT
            self.body.create_rectangle(0, y, AXIS_WIDTH, y + ROW_HEIGHT,
                                       fill='#f4f7f8', outline='#dfe7e9')
            self.body.create_text(AXIS_WIDTH / 2, y + ROW_HEIGHT / 2,
                                  text=clock.strftime('%H:%M'), fill=MUTED, font=('Segoe UI', 10))
            for col, day in enumerate(self.dates):
                key = (day, clock)
                entries = self.cells.get(key, [])
                status, color, background = cell_status(entries)
                x = AXIS_WIDTH + col * self.column_width
                selected = self.selected == key
                self.body.create_rectangle(x + 2, y + 2, x + self.column_width - 2, y + ROW_HEIGHT - 2,
                                           fill='#cce9e3' if selected else background,
                                           outline=AVAILABLE if selected else '#dfe7e9',
                                           width=2 if selected else 1)
                if entries:
                    self.body.create_text(x + self.column_width / 2, y + 20,
                                          text=clock.strftime('%H:%M'), fill=INK,
                                          font=('Segoe UI', 10))
                self.body.create_text(x + self.column_width / 2, y + (43 if entries else 32),
                                      text=status, fill=color, font=('Segoe UI', 11))

    def click(self, event):
        self.body.focus_set()
        x, y = self.body.canvasx(event.x), self.body.canvasy(event.y)
        col = int((x - AXIS_WIDTH) // self.column_width)
        row = int(y // ROW_HEIGHT)
        if x < AXIS_WIDTH or not 0 <= col < len(self.dates) or not 0 <= row < len(self.times):
            return False
        self.selected = (self.dates[col], self.times[row])
        self.draw()
        self.on_select()
        return True

    def open_cell(self, event):
        if self.click(event):
            self.on_open()

    def move_selection(self, row_delta, col_delta):
        if not self.dates or not self.times:
            return 'break'
        if self.selected:
            col, row = self.dates.index(self.selected[0]), self.times.index(self.selected[1])
        else:
            col = row = 0
        col = max(0, min(len(self.dates) - 1, col + col_delta))
        row = max(0, min(len(self.times) - 1, row + row_delta))
        self.selected = (self.dates[col], self.times[row])
        height = max(1, self.body.winfo_height())
        top = self.body.canvasy(0)
        if row * ROW_HEIGHT < top or (row + 1) * ROW_HEIGHT > top + height:
            self.body.yview_moveto(row / len(self.times))
        width = max(1, self.body.winfo_width())
        left = self.body.canvasx(0)
        cell_left = AXIS_WIDTH + col * self.column_width
        if cell_left < left or cell_left + self.column_width > left + width:
            total = AXIS_WIDTH + len(self.dates) * self.column_width
            self.body.xview_moveto(max(0, cell_left + self.column_width - width) / total)
        self.draw()
        self.on_select()
        return 'break'
