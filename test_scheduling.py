import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from pathlib import Path

from scheduling import BookingAgent, DESKTOP_DAYS, PatientDetails


class SchedulingTests(unittest.TestCase):
    def test_sample_roster_has_five_eight_hour_days_and_daily_coverage(self):
        with tempfile.TemporaryDirectory() as folder:
            agent = BookingAgent(Path(__file__).parent / 'data/doctors.csv',
                                 Path(folder) / 'roster-check.sqlite3')
            monday = datetime(2026, 12, 7)
            covered = set()
            for doctor_id in agent.doctors:
                with self.subTest(doctor=doctor_id):
                    slots = agent.scheduled_slots(doctor_id, monday, 7)
                    by_day = {}
                    for slot in slots:
                        by_day.setdefault(slot.start.date(), []).append(slot)
                        covered.add(slot.start.isoweekday())
                    self.assertEqual(len(by_day), 5)
                    self.assertEqual(len(slots), 80)
                    for day_slots in by_day.values():
                        self.assertEqual(len(day_slots), 16)
                        gaps = [(b.start-a.start).total_seconds()/60
                                for a,b in zip(day_slots,day_slots[1:])]
                        self.assertEqual(gaps.count(90), 1)
            self.assertEqual(covered, set(range(1,8)))

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.roster = Path(folder.name) / 'roster.csv'
        self.database = Path(folder.name) / 'appointments.sqlite3'
        self.roster.write_text('id,name,weekdays,start,end\nd1,Dr. Test,1,09:00,11:00\n',
                               encoding='utf-8')
        self.agent = BookingAgent(self.roster, self.database)
        self.now = datetime(2026, 11, 16, 9, 15)

    def test_three_week_window_excludes_elapsed_and_out_of_window_slots(self):
        slots = self.agent.available_slots('d1', self.now)
        self.assertEqual(len(slots), 11)
        self.assertEqual(slots[0].start, datetime(2026, 11, 16, 9, 30))
        self.assertEqual(slots[-1].start, datetime(2026, 11, 30, 10, 30))
        self.assertIsNone(self.agent.book(slots[0], slots[0].start))

    def test_competing_bookings_only_create_one_persistent_appointment(self):
        other_agent = BookingAgent(self.roster, self.database)
        slot = self.agent.available_slots('d1', self.now)[0]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda agent: agent.book(slot, self.now),
                                    (self.agent, other_agent)))
        self.assertCountEqual(results, [1, None])
        reopened_agent = BookingAgent(self.roster, self.database)
        self.assertNotIn(slot, reopened_agent.available_slots('d1', self.now))

    def test_desktop_schedule_marks_bookings_and_persists_details_once(self):
        entries = self.agent.schedule('d1', self.now, DESKTOP_DAYS)
        self.assertEqual(len(entries), 7)
        slot, booked = entries[0]
        self.assertFalse(booked)
        patient = PatientDetails(' Test Patient ', 32, 'Prefer not to say', 'Example note')
        self.assertEqual(self.agent.book(slot, self.now, patient, DESKTOP_DAYS), 1)
        self.assertIsNone(self.agent.book(slot, self.now, patient, DESKTOP_DAYS))
        self.assertEqual(self.agent.schedule('d1', self.now, DESKTOP_DAYS)[0], (slot, True))
        with closing(sqlite3.connect(self.database)) as connection:
            self.assertEqual(connection.execute('SELECT * FROM appointment_details').fetchall(),
                             [(1, 'Test Patient', 32, 'Prefer not to say', 'Example note')])

    def test_required_patient_details_are_validated(self):
        for fields in [('', 32, 'Male'), ('Test', -1, 'Male'), ('Test', 32, '')]:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                PatientDetails(*fields)

    def test_legacy_database_is_backed_up_and_reservations_stay_booked(self):
        legacy_path = self.database.parent / 'legacy.sqlite3'
        with closing(sqlite3.connect(legacy_path)) as connection, connection:
            connection.execute('CREATE TABLE appointments (id TEXT PRIMARY KEY, owner TEXT, doctor TEXT, slot TEXT)')
            connection.execute('INSERT INTO appointments VALUES (?, ?, ?, ?)',
                               ('old-reference', 'local-patient', 'd1', '2026-11-16T09:30'))
            connection.execute('CREATE TABLE appointment_details '
                               '(appointment_id TEXT PRIMARY KEY, name TEXT, age INTEGER, gender TEXT, description TEXT)')
            connection.execute('INSERT INTO appointment_details VALUES (?, ?, ?, ?, ?)',
                               ('old-reference', 'Test Patient', 32, 'Male', 'Example note'))
        agent = BookingAgent(self.roster, legacy_path)
        entries = agent.schedule('d1', self.now, DESKTOP_DAYS)
        self.assertTrue(entries[0][1])
        self.assertIsNone(agent.book(entries[0][0], self.now))
        backup_path = Path(str(legacy_path) + '.legacy-backup.sqlite3')
        self.assertTrue(backup_path.exists())
        with closing(sqlite3.connect(backup_path)) as connection:
            self.assertEqual(connection.execute('SELECT id FROM appointments').fetchone()[0], 'old-reference')
        with closing(sqlite3.connect(legacy_path)) as connection:
            self.assertEqual(connection.execute('SELECT name FROM appointment_details').fetchone()[0], 'Test Patient')
        reopened = BookingAgent(self.roster, legacy_path)
        self.assertEqual(reopened.schedule('d1', self.now, DESKTOP_DAYS), entries)

    def test_legacy_database_without_details_can_be_migrated(self):
        legacy_path = self.database.parent / 'legacy-no-details.sqlite3'
        with closing(sqlite3.connect(legacy_path)) as connection, connection:
            connection.execute('CREATE TABLE appointments (id TEXT PRIMARY KEY, owner TEXT, doctor TEXT, slot TEXT)')
        agent = BookingAgent(self.roster, legacy_path)
        self.assertTrue(agent.available_slots('d1', self.now))
