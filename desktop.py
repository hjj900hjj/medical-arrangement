"""Windows desktop interface for the medical interview and appointment roster."""

import argparse
import sqlite3
import sys
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from tkinter import messagebox, ttk

from scheduling import BookingAgent, DESKTOP_DAYS, GENDERS, PatientDetails
from schedule_grid import ScheduleGrid
from server import LLMError, interview_turn, load_config


HOME = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve().parent
BUNDLE = Path(getattr(sys, '_MEIPASS', HOME))
BACKGROUND = '#f1f5f6'
WHITE = '#ffffff'
INK = '#172d35'
MUTED = '#48626b'
TEAL = '#136b62'
OPENING = "Hi, I'm here to help you think through what's going on. What's been bothering you?"


def center_dialog(dialog, parent):
    """Size a completed dialog and position it over the current parent window."""
    parent.update_idletasks()
    dialog.update_idletasks()
    width, height = dialog.winfo_reqwidth(), dialog.winfo_reqheight()
    x = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
    y = parent.winfo_rooty() + (parent.winfo_height() - height) // 2
    dialog.geometry(f'{width}x{height}+{x}+{y}')
    dialog.deiconify()
    dialog.lift()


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
        self.week_offset = 0
        self.failed_pending = None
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
        self.retry_button = ttk.Button(composer, text='Retry', command=self.retry, state='disabled')
        self.retry_button.pack(side='right', padx=(8, 0))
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

        navigation = tk.Frame(parent, bg=WHITE)
        navigation.pack(fill='x', pady=(0, 7))
        self.previous_week = ttk.Button(navigation, text='Previous 7 days', command=lambda: self.change_week(-1))
        self.previous_week.pack(side='left')
        self.next_week = ttk.Button(navigation, text='Next 7 days', command=lambda: self.change_week(1))
        self.next_week.pack(side='right')
        self.week_label = tk.StringVar()
        tk.Label(navigation, textvariable=self.week_label, bg=WHITE, fg=INK,
                 font=('Segoe UI', 10)).pack(expand=True)
        self.label(parent, '✓ Available   × Booked   — Off duty / past time').pack(anchor='w', pady=(0, 4))
        self.label(parent, 'Book directly: double-click a green ✓ time.').pack(anchor='w', pady=(0, 3))
        self.label(parent, 'Numbers count doctors sharing the same time.').pack(anchor='w', pady=(0, 8))
        self.schedule = ScheduleGrid(parent, self.update_selection, self.booking_form)
        self.schedule.pack(fill='both', expand=True)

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
        index = self.doctor.current()
        doctor_ids = self.filtered_ids[index - 1:index] if index > 0 else self.filtered_ids
        now = datetime.now()
        start_date = now.date() + timedelta(days=self.week_offset * 7)
        dates = [start_date + timedelta(days=i) for i in range(7)]
        self.week_label.set(f'{dates[0]:%b %d} – {dates[-1]:%b %d}')
        self.previous_week.configure(state='normal' if self.week_offset else 'disabled')
        self.next_week.configure(state='normal' if self.week_offset == 0 else 'disabled')
        try:
            slots = [entry for key in doctor_ids for entry in self.agent.schedule(key, now, DESKTOP_DAYS)]
        except sqlite3.Error:
            self.schedule.set_entries([], dates)
            self.rows = self.schedule.cells
            self.update_selection()
            self.schedule_status.set('Could not read bookings. Try Refresh.')
            return
        self.schedule.set_entries(slots, dates)
        self.rows = self.schedule.cells
        self.update_selection()

    def change_week(self, direction):
        self.week_offset = max(0, min(1, self.week_offset + direction))
        self.schedule.selected = None
        self.refresh()

    def selected_slot(self):
        entries = self.schedule.selected_entries()
        return next((entry for entry in entries if not entry[1]), entries[0] if entries else None)

    def shortcuts_blocked(self):
        return self.urgent

    def update_selection(self):
        selected = self.selected_slot()
        self.confirm_button.configure(state='normal' if selected and not selected[1]
                                      and not self.shortcuts_blocked() else 'disabled')
        if self.urgent:
            text = 'Seek local emergency care immediately.'
        elif not self.rows:
            text = 'No appointments this week. Try another doctor or week.'
        elif selected and selected[1]:
            text = 'This time is already booked.'
        elif selected:
            entries = self.schedule.selected_entries()
            available = sum(not booked for _, booked in entries)
            slot = selected[0]
            text = f'{slot.start:%a %b %d, %H:%M} · {available} available'
        elif self.schedule.selected:
            day, clock = self.schedule.selected
            if datetime.combine(day, clock) <= datetime.now():
                text = 'This time has passed. Choose a future green ✓ time.'
            else:
                text = 'Not on duty at this time. Choose a green ✓ time.'
        else:
            text = 'Double-click a green ✓ time to book. No chat required.'
        self.schedule_status.set(text)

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
        pending = self.messages + [{'role': 'user', 'content': message}]
        self.messages = pending
        self.add_message('You', message)
        self.input.delete(0, 'end')
        self.start_request(pending, config)

    def retry(self):
        if self.send_button.instate(['disabled']) or self.failed_pending is None:
            return
        try:
            config = load_config(self.config_path)
        except LLMError as error:
            self.chat_status.set(str(error))
            return
        self.start_request(self.failed_pending, config)

    def start_request(self, pending, config):
        self.failed_pending = None
        self.retry_button.configure(state='disabled')
        self.chat_status.set('Assistant is replying…')
        self.send_button.configure(state='disabled')
        self.update_selection()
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
            self.failed_pending = pending
            self.retry_button.configure(state='normal')
            self.chat_status.set(f'{error} Click Retry to resend this message.')
            self.update_selection()
            return
        except Exception:
            self.failed_pending = pending
            self.retry_button.configure(state='normal')
            self.chat_status.set('Could not get a reply. Click Retry to try again.')
            self.update_selection()
            return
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
        # Refresh just before opening: keep expired or newly booked times out of the form.
        self.refresh()
        selected = self.selected_slot()
        if not selected or selected[1] or self.shortcuts_blocked():
            return
        available = [slot for slot, booked in self.schedule.selected_entries() if not booked]
        if len(available) > 1:
            self.root.wait_window(DoctorChoice(self, available))
        else:
            self.root.wait_window(BookingForm(self, selected[0]))

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.root.destroy()


class DoctorChoice(tk.Toplevel):
    """Choose the specific doctor before booking a shared grid time."""
    def __init__(self, desktop, slots):
        super().__init__(desktop.root, bg=WHITE)
        self.withdraw()
        self.title('Choose a doctor')
        self.transient(desktop.root)
        self.resizable(False, False)
        frame = tk.Frame(self, bg=WHITE, padx=22, pady=18)
        frame.pack(fill='both', expand=True)
        desktop.label(frame, 'Choose a doctor', 18, INK).pack(anchor='w')
        desktop.label(frame, f'{slots[0].start:%A, %B %d at %H:%M}').pack(anchor='w', pady=(4, 10))
        choice = ttk.Combobox(frame, state='readonly', width=38,
                              values=[f'{desktop.agent.doctors[s.doctor_id][0]} · '
                                      f'{desktop.agent.doctors[s.doctor_id][1]}' for s in slots])
        choice.current(0)
        choice.pack(fill='x', pady=(0, 14))

        def proceed():
            slot = slots[choice.current()]
            self.destroy()
            desktop.root.wait_window(BookingForm(desktop, slot))

        ttk.Button(frame, text='Continue', style='Accent.TButton', command=proceed).pack(side='right')
        ttk.Button(frame, text='Cancel', command=self.destroy).pack(side='right', padx=8)
        self.bind('<Escape>', lambda _: self.destroy())
        center_dialog(self, desktop.root)
        self.grab_set()
        choice.focus_set()


class BookingForm(tk.Toplevel):
    def __init__(self, desktop, slot):
        super().__init__(desktop.root, bg=WHITE)
        self.withdraw()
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
        center_dialog(self, desktop.root)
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
