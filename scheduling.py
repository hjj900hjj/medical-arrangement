"""Local scheduling tools backed by a recurring duty roster and SQLite."""

import csv
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path


SLOT_LENGTH = timedelta(minutes=30)
SCHEDULE_DAYS = 21
PAGE_SIZE = 8
DESKTOP_DAYS = 14
GENDERS = ('Female', 'Male', 'Non-binary', 'Another identity', 'Prefer not to say')


@dataclass(frozen=True)
class PatientDetails:
    name: str
    age: int
    gender: str
    description: str = ''

    def __post_init__(self):
        if not 1 <= len(self.name.strip()) <= 100:
            raise ValueError('Enter a name of up to 100 characters.')
        if type(self.age) is not int or not 0 <= self.age <= 130:
            raise ValueError('Enter a whole age between 0 and 130.')
        if self.gender not in GENDERS:
            raise ValueError('Choose a gender.')
        if len(self.description) > 500:
            raise ValueError('Keep the description to 500 characters or fewer.')


@dataclass(frozen=True)
class Slot:
    doctor_id: str
    start: datetime

    @property
    def timestamp(self):
        return self.start.isoformat(timespec='minutes')


class BookingAgent:
    def __init__(self, roster_path, database_path):
        self.database_path = database_path
        self.doctors = {}
        with open(roster_path, newline='', encoding='utf-8-sig') as roster:
            rows = csv.DictReader(roster)
            required = {'name', 'weekdays', 'start', 'end'}
            if not required.issubset(rows.fieldnames or []):
                raise ValueError('Roster requires name, weekdays, start and end columns.')
            for row in rows:
                self.add_shift(row)
        if not self.doctors:
            raise ValueError('The roster has no doctors.')
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            columns = {row[1] for row in connection.execute('PRAGMA table_info(appointments)')}
            legacy = bool(columns) and {'id', 'doctor', 'slot', 'owner'} <= columns
            if columns and not legacy and not {'id', 'doctor_id', 'starts_at'} <= columns:
                raise ValueError('The appointment database has an unsupported format.')
            if legacy:
                backup_path = Path(str(self.database_path) + '.legacy-backup.sqlite3')
                if not backup_path.exists():
                    with closing(sqlite3.connect(backup_path)) as backup:
                        connection.backup(backup)
                connection.execute('BEGIN IMMEDIATE')
                connection.execute('ALTER TABLE appointments RENAME TO appointments_legacy')
                details_exist = connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='appointment_details'"
                ).fetchone()
                if details_exist:
                    connection.execute('ALTER TABLE appointment_details RENAME TO appointment_details_legacy')
            connection.execute('''
                CREATE TABLE IF NOT EXISTS appointments (
                    id INTEGER PRIMARY KEY,
                    doctor_id TEXT NOT NULL,
                    starts_at TEXT NOT NULL,
                    UNIQUE (doctor_id, starts_at)
                )
            ''')
            connection.execute('''
                CREATE TABLE IF NOT EXISTS appointment_details (
                    appointment_id INTEGER PRIMARY KEY REFERENCES appointments(id),
                    name TEXT NOT NULL,
                    age INTEGER NOT NULL,
                    gender TEXT NOT NULL,
                    description TEXT NOT NULL
                )
            ''')
            if legacy:
                migrated_ids = {}
                for old_id, doctor_id, timestamp in connection.execute(
                        'SELECT id, doctor, slot FROM appointments_legacy'):
                    start = datetime.fromisoformat(timestamp)
                    if start.tzinfo is not None:
                        start = start.astimezone().replace(tzinfo=None)
                    timestamp = start.isoformat(timespec='minutes')
                    connection.execute(
                        'INSERT INTO appointments (doctor_id, starts_at) VALUES (?, ?) '
                        'ON CONFLICT (doctor_id, starts_at) DO NOTHING', (doctor_id, timestamp))
                    new_id = connection.execute(
                        'SELECT id FROM appointments WHERE doctor_id=? AND starts_at=?',
                        (doctor_id, timestamp)).fetchone()[0]
                    migrated_ids[str(old_id)] = new_id
                if details_exist:
                    for old_id, name, age, gender, description in connection.execute(
                            'SELECT appointment_id, name, age, gender, description FROM appointment_details_legacy'):
                        if str(old_id) in migrated_ids:
                            connection.execute('INSERT OR IGNORE INTO appointment_details VALUES (?, ?, ?, ?, ?)',
                                               (migrated_ids[str(old_id)], name, age, gender, description))

    def add_shift(self, row):
        name = (row['name'] or '').strip()
        doctor_id = (row.get('id') or '').strip() or name
        department = (row.get('department') or '').strip()
        weekdays = {int(day) for day in (row['weekdays'] or '').split('|')}
        start, end = (time.fromisoformat(row[field] or '') for field in ('start', 'end'))
        if (not name or not weekdays <= set(range(1, 8)) or start >= end
                or any(value.tzinfo or value.second or value.microsecond
                       or value.minute % 30 for value in (start, end))):
            raise ValueError('Use a doctor name, weekdays 1–7 and same-day half-hour shift boundaries.')
        doctor = self.doctors.setdefault(doctor_id, (name, department, []))
        if doctor[:2] != (name, department):
            raise ValueError(f'Conflicting doctor details for {doctor_id}.')
        doctor[2].append((weekdays, start, end))

    def scheduled_slots(self, doctor_id, now, days=SCHEDULE_DAYS):
        slots = set()
        for offset in range(days):
            day = now.date() + timedelta(days=offset)
            for weekdays, start, end in self.doctors[doctor_id][2]:
                if day.isoweekday() not in weekdays:
                    continue
                cursor = datetime.combine(day, start)
                shift_end = datetime.combine(day, end)
                while cursor + SLOT_LENGTH <= shift_end:
                    if cursor > now:
                        slots.add(Slot(doctor_id, cursor))
                    cursor += SLOT_LENGTH
        return sorted(slots, key=lambda slot: slot.start)

    def schedule(self, doctor_id, now, days=SCHEDULE_DAYS):
        with closing(sqlite3.connect(self.database_path)) as connection:
            booked = {row[0] for row in connection.execute(
                'SELECT starts_at FROM appointments WHERE doctor_id = ?', (doctor_id,)
            )}
        return [(slot, slot.timestamp in booked)
                for slot in self.scheduled_slots(doctor_id, now, days)]

    def available_slots(self, doctor_id, now):
        return [slot for slot, booked in self.schedule(doctor_id, now) if not booked]

    def book(self, slot, now, patient=None, days=SCHEDULE_DAYS):
        if slot not in self.scheduled_slots(slot.doctor_id, now, days):
            return None
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            cursor = connection.execute(
                'INSERT INTO appointments (doctor_id, starts_at) VALUES (?, ?) '
                'ON CONFLICT (doctor_id, starts_at) DO NOTHING',
                (slot.doctor_id, slot.timestamp),
            )
            if not cursor.rowcount:
                return None
            appointment_id = cursor.lastrowid
            if patient is not None:
                connection.execute(
                    'INSERT INTO appointment_details VALUES (?, ?, ?, ?, ?)',
                    (appointment_id, patient.name.strip(), patient.age, patient.gender,
                     patient.description.strip()),
                )
            return appointment_id

    def run(self):
        doctor_ids = list(self.doctors)
        for number, doctor_id in enumerate(doctor_ids, 1):
            name, department, _ = self.doctors[doctor_id]
            label = f'{name} ({department})' if department else name
            print(f'{number}. {label}')
        choice = choose_number('Choose a doctor, or 0 to go back: ', len(doctor_ids))
        if choice == 0:
            return
        doctor_id = doctor_ids[choice - 1]
        slots = self.available_slots(doctor_id, datetime.now())
        if not slots:
            print('This doctor has no available times in the next 21 days.')
            return
        for offset in range(0, len(slots), PAGE_SIZE):
            page = slots[offset:offset + PAGE_SIZE]
            print('\nAvailable times (local time):')
            for number, slot in enumerate(page, 1):
                print(f'{number}. {slot.start:%a %Y-%m-%d %H:%M}')
            has_next = offset + len(page) < len(slots)
            next_option = len(page) + 1
            if has_next:
                print(f'{next_option}. More times')
            choice = choose_number('Choose a time, or 0 to go back: ', len(page) + has_next)
            if choice == 0:
                return
            if has_next and choice == next_option:
                continue
            slot = page[choice - 1]
            name = self.doctors[doctor_id][0]
            if input(f'Book {name} on {slot.start:%Y-%m-%d at %H:%M}? [y/N]: ').strip().lower() in ('y', 'yes'):
                booking_id = self.book(slot, datetime.now())
                if booking_id is None:
                    print('That time is no longer available. Type /book to see current times.')
                else:
                    print(f'Appointment booked. Confirmation #{booking_id}.')
            return


def choose_number(prompt, maximum):
    while True:
        try:
            number = int(input(prompt))
        except ValueError:
            number = -1
        if 0 <= number <= maximum:
            return number
        print('Enter one of the displayed numbers.')
