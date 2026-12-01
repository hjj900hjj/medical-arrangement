"""Windows desktop interface for the medical interview and appointment roster."""

import argparse
import sqlite3
import sys
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk

from scheduling import BookingAgent, DESKTOP_DAYS, GENDERS, PatientDetails
from server import LLMError, interview_turn, load_config


HOME = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve().parent
BUNDLE = Path(getattr(sys, '_MEIPASS', HOME))
BACKGROUND = '#f1f5f6'
WHITE = '#ffffff'
INK = '#172d35'
MUTED = '#48626b'
TEAL = '#136b62'
OPENING = "Hi, I'm here to help you think through what's going on. What's been bothering you?"


class Desktop:
    def __init__(self, root, agent, config_path):
        self.root = root
        self.agent = agent
        self.config_path = config_path
        self.messages = [{'role': 'assistant', 'content': OPENING}]
        self.urgent = False
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.departments = sorted({doctor[1] for doctor in agent.doctors.values() if doctor[1]})
        self.doctor_ids = list(agent.doctors)
        self.rows = {}
        self.root.title('Medical Arrangement')
        self.root.geometry('1220x770')
        self.root.minsize(940, 620)
        self.root.configure(bg=BACKGROUND)
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self.build()
        self.add_message('Assistant', OPENING)
        self.refresh()

    def build(self):
        style = ttk.Style()
        style.theme_use('clam')
        style.configure('.', font=('Segoe UI', 10), foreground=INK)
        style.configure('Accent.TButton', background=TEAL, foreground=WHITE, padding=(14, 8))
        style.map('Accent.TButton', background=[('disabled', '#a1b0af'), ('active', '#0c534b')])
        style.configure('Treeview', rowheight=33, background=WHITE, fieldbackground=WHITE)
        style.configure('Treeview.Heading', font=('Segoe UI Semibold', 10), background='#e7eef0')
        style.map('Treeview', background=[('selected', '#cce9e3')], foreground=[('selected', INK)])

        banner = tk.Frame(self.root, bg='#102e37', padx=26, pady=17)
        banner.pack(fill='x')
        tk.Label(banner, text='Medical Arrangement', bg='#102e37', fg=WHITE,
                 font=('Segoe UI Semibold', 20)).pack(anchor='w')
        split = ttk.Panedwindow(self.root, orient='horizontal')
        split.pack(fill='both', expand=True, padx=18, pady=18)
        chat = tk.Frame(split, bg=WHITE, padx=18, pady=16)
        schedule = tk.Frame(split, bg=WHITE, padx=18, pady=16)
        split.add(chat, weight=5)
        split.add(schedule, weight=6)
        self.build_chat(chat)
        self.build_schedule(schedule)

    @staticmethod
    def label(parent, text, size=10, color=MUTED):
        return tk.Label(parent, text=text, bg=WHITE, fg=color,
                        font=('Segoe UI Semibold' if size >= 16 else 'Segoe UI', size))

    def build_chat(self, parent):
        self.label(parent, 'Chat', 18, INK).pack(anchor='w')
        self.label(parent, 'Preliminary guidance only. For an emergency, seek local emergency care.',
                   ).pack(anchor='w', pady=(3, 12))
        transcript = tk.Frame(parent, bg='#f4f8f8')
        transcript.pack(fill='both', expand=True)
        self.chat = tk.Text(transcript, wrap='word', height=10, width=43, bg='#f4f8f8', fg=INK,
                            relief='flat', padx=14, pady=12, font=('Segoe UI', 11), state='disabled')
        scrollbar = ttk.Scrollbar(transcript, command=self.chat.yview)
        scrollbar.pack(side='right', fill='y')
        self.chat.configure(yscrollcommand=scrollbar.set)
        self.chat.pack(side='left', fill='both', expand=True)
        self.chat.tag_configure('speaker', foreground=TEAL, font=('Segoe UI Semibold', 10))
        self.label(parent, 'Messages go to OpenAI. Keep identifying details in the booking form.',
                   ).pack(anchor='w', pady=(10, 6))
        composer = tk.Frame(parent, bg=WHITE)
        composer.pack(fill='x')
        self.input = ttk.Entry(composer, font=('Segoe UI', 11))
        self.input.pack(side='left', fill='x', expand=True, ipady=7)
        self.input.bind('<Return>', lambda _: self.send())
        self.send_button = ttk.Button(composer, text='Send', style='Accent.TButton', command=self.send)
        self.send_button.pack(side='right', padx=(8, 0))
        self.chat_status = tk.StringVar()
        tk.Label(parent, textvariable=self.chat_status, bg=WHITE, fg=MUTED,
                 font=('Segoe UI', 10)).pack(anchor='w', pady=(5, 0))
        self.input.focus_set()

    def build_schedule(self, parent):
        self.label(parent, 'Appointments', 18, INK).pack(anchor='w')
        self.label(parent, 'Next 14 days · 30-minute visits · Local time').pack(anchor='w', pady=(3, 12))
        filters = tk.Frame(parent, bg=WHITE)
        filters.pack(fill='x', pady=(0, 9))
        self.department = ttk.Combobox(filters, values=['All departments', *self.departments],
                                       state='readonly', width=21)
        self.department.current(0)
        self.department.pack(side='left', fill='x', expand=True, padx=(0, 8))
        self.department.bind('<<ComboboxSelected>>', lambda _: self.set_doctor_filter())
        self.doctor = ttk.Combobox(filters, state='readonly', width=20)
        self.doctor.pack(side='left', fill='x', expand=True)
        self.doctor.bind('<<ComboboxSelected>>', lambda _: self.refresh())

        table = tk.Frame(parent, bg=WHITE)
        table.pack(fill='both', expand=True)
        columns = ('day', 'time', 'doctor', 'status')
        self.schedule = ttk.Treeview(table, columns=columns, show='headings', selectmode='browse',
                                     height=10)
        for column, width in zip(columns, (125, 56, 140, 81)):
            self.schedule.heading(column, text=column.capitalize())
            self.schedule.column(column, width=width, minwidth=50)
        self.schedule.tag_configure('booked', foreground='#6c7476', background='#f0f2f2')
        self.schedule.tag_configure('available', foreground=TEAL)
        scrollbar = ttk.Scrollbar(table, command=self.schedule.yview)
        scrollbar.pack(side='right', fill='y')
        self.schedule.configure(yscrollcommand=scrollbar.set)
        self.schedule.pack(side='left', fill='both', expand=True)
        self.schedule.bind('<<TreeviewSelect>>', lambda _: self.update_selection())
        self.schedule.bind('<Double-1>', self.open_selected_row)

        footer = tk.Frame(parent, bg=WHITE)
        footer.pack(fill='x', pady=(10, 0))
        self.schedule_status = tk.StringVar()
        tk.Label(footer, textvariable=self.schedule_status, bg=WHITE, fg=MUTED,
                 font=('Segoe UI', 10), wraplength=245, justify='left').pack(side='left', fill='x')
        self.confirm_button = ttk.Button(footer, text='Select time', style='Accent.TButton',
                                         command=self.booking_form)
        self.confirm_button.pack(side='right')
        ttk.Button(footer, text='Refresh', command=self.refresh).pack(side='right', padx=8)
        self.set_doctor_filter()

    def set_doctor_filter(self):
        department = self.department.get()
        self.filtered_ids = [key for key in self.doctor_ids
                             if self.department.current() == 0 or self.agent.doctors[key][1] == department]
        self.doctor['values'] = ['All doctors', *(self.agent.doctors[key][0] for key in self.filtered_ids)]
        self.doctor.current(0)
        self.refresh()

    def refresh(self):
        for item in self.schedule.get_children():
            self.schedule.delete(item)
        self.rows.clear()
        index = self.doctor.current()
        doctor_ids = self.filtered_ids[index - 1:index] if index > 0 else self.filtered_ids
        now = datetime.now()
        try:
            slots = [entry for key in doctor_ids for entry in self.agent.schedule(key, now, DESKTOP_DAYS)]
        except sqlite3.Error:
            self.update_selection()
            self.schedule_status.set('Could not read bookings. Try Refresh.')
            return
        for slot, booked in sorted(slots, key=lambda entry: entry[0].start):
            status = 'Booked' if booked else 'Available'
            item = self.schedule.insert('', 'end', values=(
                slot.start.strftime('%a %b %d'), slot.start.strftime('%H:%M'),
                self.agent.doctors[slot.doctor_id][0], status), tags=(status.lower(),))
            self.rows[item] = (slot, booked)
        self.update_selection()

    def selected_slot(self):
        selection = self.schedule.selection()
        return self.rows.get(selection[0]) if selection else None

    def shortcuts_blocked(self):
        return self.urgent or self.send_button.instate(['disabled'])

    def update_selection(self):
        selected = self.selected_slot()
        self.confirm_button.configure(state='normal' if selected and not selected[1]
                                      and not self.shortcuts_blocked() else 'disabled')
        if self.urgent:
            text = 'Seek local emergency care immediately.'
        elif not self.rows:
            text = 'No upcoming shifts for this selection.'
        elif selected and selected[1]:
            text = 'This time is already booked.'
        else:
            text = 'Choose an available time.'
        self.schedule_status.set(text)

    def open_selected_row(self, event):
        if self.schedule.identify_row(event.y):
            self.booking_form()

    def add_message(self, speaker, message):
        self.chat.configure(state='normal')
        self.chat.insert('end', speaker + '\n', 'speaker')
        self.chat.insert('end', message + '\n\n')
        self.chat.configure(state='disabled')
        self.chat.see('end')

    def send(self):
        message = self.input.get().strip()
        if self.send_button.instate(['disabled']) or not message:
            return
        if len(message) > 4000:
            self.chat_status.set('Keep messages to 4,000 characters or fewer.')
            return
        try:
            config = load_config(self.config_path)
        except LLMError as error:
            self.chat_status.set(str(error))
            return
        self.chat_status.set('Assistant is replying…')
        self.send_button.configure(state='disabled')
        self.update_selection()
        pending = self.messages + [{'role': 'user', 'content': message}]
        future = self.pool.submit(interview_turn, pending, config, departments=self.departments)
        self.root.after(75, self.receive, future, pending)

    def receive(self, future, pending):
        if not future.done():
            self.root.after(75, self.receive, future, pending)
            return
        self.send_button.configure(state='normal')
        try:
            result = future.result()
        except LLMError as error:
            self.chat_status.set(f'{error} Press Send to retry.')
            self.update_selection()
            return
        self.add_message('You', pending[-1]['content'])
        if self.input.get().strip() == pending[-1]['content']:
            self.input.delete(0, 'end')
        self.add_message('Assistant', result['reply'])
        self.messages = pending + [{'role': 'assistant', 'content': result['reply']}]
        self.chat_status.set('')
        if result['urgent']:
            self.urgent = True
            self.add_message('Urgent', 'Seek local emergency care immediately. Do not wait for this chat.')
        if result['booking'] == 'show' and not self.urgent:
            department = result['department']
            if department:
                self.department.set(department)
            else:
                self.department.current(0)
            self.set_doctor_filter()
            self.schedule.focus_set()
        self.update_selection()

    def booking_form(self):
        selected = self.selected_slot()
        if not selected or selected[1] or self.shortcuts_blocked():
            return
        self.root.wait_window(BookingForm(self, selected[0]))

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.root.destroy()


class BookingForm(tk.Toplevel):
    def __init__(self, desktop, slot):
        super().__init__(desktop.root, bg=WHITE)
        self.desktop = desktop
        self.slot = slot
        self.title('Confirm appointment')
        self.transient(desktop.root)
        self.resizable(False, False)
        frame = tk.Frame(self, bg=WHITE, padx=22, pady=18)
        frame.pack(fill='both', expand=True)
        name = desktop.agent.doctors[slot.doctor_id][0]
        desktop.label(frame, name, 18, INK).pack(anchor='w')
        desktop.label(frame, f'{slot.start:%A, %B %d at %H:%M} · 30 minutes').pack(anchor='w')
        self.name = self.field(frame, 'Full name', ttk.Entry(frame))
        self.age = self.field(frame, 'Age', ttk.Entry(frame))
        self.gender = self.field(frame, 'Gender', ttk.Combobox(frame, values=GENDERS, state='readonly'))
        self.description = self.field(frame, 'Symptoms or reason for visit (optional)',
                                      tk.Text(frame, height=4, width=42, wrap='word',
                                              bg='#f4f8f8', fg=INK, font=('Segoe UI', 10)))
        self.status = tk.StringVar()
        tk.Label(frame, textvariable=self.status, bg=WHITE, fg='#9d3232',
                 wraplength=325).pack(anchor='w', pady=7)
        buttons = tk.Frame(frame, bg=WHITE)
        buttons.pack(fill='x')
        ttk.Button(buttons, text='Confirm appointment', style='Accent.TButton',
                   command=self.confirm).pack(side='right')
        ttk.Button(buttons, text='Cancel', command=self.destroy).pack(side='right', padx=7)
        self.bind('<Escape>', lambda _: self.destroy())
        self.grab_set()
        self.name.focus_set()

    def field(self, frame, label, widget):
        self.desktop.label(frame, label, color=INK).pack(anchor='w', pady=(9, 3))
        widget.pack(fill='x')
        return widget

    def confirm(self):
        try:
            age = int(self.age.get().strip())
        except ValueError:
            self.status.set('Enter a whole age between 0 and 130.')
            return
        try:
            patient = PatientDetails(self.name.get(), age, self.gender.get(),
                                     self.description.get('1.0', 'end-1c').strip())
            booking_id = self.desktop.agent.book(self.slot, datetime.now(), patient, DESKTOP_DAYS)
        except ValueError as error:
            self.status.set(str(error))
            return
        except sqlite3.Error:
            self.status.set('Could not save the appointment. Please try again.')
            return
        self.desktop.refresh()
        if booking_id is None:
            self.status.set('This time is no longer available. Close this form and choose another time.')
            return
        doctor = self.desktop.agent.doctors[self.slot.doctor_id][0]
        self.desktop.add_message('Appointments', f'Confirmed with {doctor} on '
                                 f'{self.slot.start:%a, %b %d at %H:%M}. Reference #{booking_id}.')
        self.desktop.schedule_status.set(f'Appointment confirmed · #{booking_id}')
        self.destroy()


def main():
    parser = argparse.ArgumentParser(description='Medical Arrangement desktop app')
    roster = HOME / 'data' / 'doctors.csv'
    parser.add_argument('--doctors', type=Path,
                        default=roster if roster.exists() else BUNDLE / 'data' / 'doctors.csv')
    args = parser.parse_args()
    root = tk.Tk()
    try:
        agent = BookingAgent(args.doctors, HOME / 'appointments.sqlite3')
    except (OSError, ValueError, sqlite3.Error) as error:
        root.withdraw()
        messagebox.showerror('Could not open the schedule', str(error), parent=root)
        root.destroy()
        return 1
    Desktop(root, agent, HOME / 'config.json')
    root.mainloop()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
