"""Regression checks for optimistic chat and the weekly scheduling grid."""
import unittest
from concurrent.futures import Future
from datetime import datetime, timedelta
from unittest.mock import Mock, patch

from desktop import Desktop, OPENING
from schedule_grid import cell_status, group_slots
from scheduling import Slot
from server import LLMError


class EntryStub:
    def __init__(self, text):
        self.text = text

    def get(self):
        return self.text

    def delete(self, *args):
        self.text = ''


class DesktopChatTests(unittest.TestCase):
    def setUp(self):
        self.app = Desktop.__new__(Desktop)
        self.app.root = Mock()
        self.app.pool = Mock()
        self.app.config_path = 'unused-config-path'
        self.app.departments = ['General Practice']
        self.app.messages = [{'role': 'assistant', 'content': OPENING}]
        self.app.input = EntryStub('My head hurts')
        self.app.send_button = Mock()
        self.app.send_button.instate.return_value = False
        self.app.retry_button = Mock()
        self.app.chat_status = Mock()
        self.app.add_message = Mock()
        self.app.update_selection = Mock()
        self.app.failed_pending = None
        self.app.urgent = False
        self.future = Future()
        self.app.pool.submit.return_value = self.future
        self.config = {'api_key': 'test-only', 'model': 'test-model'}

    def send(self):
        with patch('desktop.load_config', return_value=self.config):
            self.app.send()

    def test_message_appears_before_reply_finishes(self):
        def submit(*args, **kwargs):
            self.app.add_message.assert_called_once_with('You', 'My head hurts')
            self.assertEqual(self.app.input.get(), '')
            return self.future
        self.app.pool.submit.side_effect = submit
        self.send()
        self.assertFalse(self.future.done())
        self.assertEqual(self.app.messages[-1], {'role': 'user', 'content': 'My head hurts'})
        self.app.send_button.configure.assert_called_with(state='disabled')

    def test_retry_does_not_duplicate_user_message_or_clear_next_draft(self):
        self.send()
        self.future.set_exception(LLMError('Connection failed'))
        pending = list(self.app.messages)
        self.app.receive(self.future, pending)
        self.app.add_message.assert_called_once_with('You', 'My head hurts')
        self.app.retry_button.configure.assert_called_with(state='normal')
        self.app.input.text = 'A draft for my next message'
        retry_future = Future()
        self.app.pool.submit.return_value = retry_future
        with patch('desktop.load_config', return_value=self.config):
            self.app.retry()
        retry_future.set_result({'reply': 'When did it start?', 'urgent': False, 'booking': 'none'})
        self.app.receive(retry_future, pending)
        self.assertEqual(self.app.input.get(), 'A draft for my next message')
        self.assertEqual(self.app.add_message.call_count, 2)
        self.assertEqual(sum(m['role'] == 'user' for m in self.app.messages), 1)
        self.assertEqual(self.app.messages[-1]['content'], 'When did it start?')

    def test_new_message_after_error_preserves_unanswered_message(self):
        self.send()
        self.future.set_exception(LLMError('Connection failed'))
        self.app.receive(self.future, list(self.app.messages))
        self.app.input.text = 'It started this morning'
        self.send()
        pending = self.app.pool.submit.call_args.args[1]
        self.assertEqual([m['content'] for m in pending if m['role'] == 'user'],
                         ['My head hurts', 'It started this morning'])
        self.assertIsNone(self.app.failed_pending)


class ScheduleGridTests(unittest.TestCase):
    def test_manual_booking_is_available_while_chat_request_is_running(self):
        app = Desktop.__new__(Desktop)
        app.urgent = False
        app.send_button = Mock()
        app.send_button.instate.return_value = True
        self.assertFalse(app.shortcuts_blocked())
        app.urgent = True
        self.assertTrue(app.shortcuts_blocked())

    def test_grouping_preserves_mixed_statuses_and_separates_dates(self):
        start = datetime(2026, 12, 2, 9, 30)
        a, b = Slot('a', start), Slot('b', start)
        next_week = Slot('a', start + timedelta(days=7))
        dates = [start.date() + timedelta(days=i) for i in range(7)]
        cells = group_slots([(a, True), (b, False), (next_week, False)], dates)
        self.assertEqual(cells, {(start.date(), start.time()): [(a, True), (b, False)]})
        self.assertEqual(cell_status(cells[(start.date(), start.time())])[0], '✓ 1  × 1')
        self.assertEqual(group_slots([(next_week, False)], [next_week.start.date()]),
                         {(next_week.start.date(), next_week.start.time()): [(next_week, False)]})

    def test_booked_available_and_no_shift_are_distinct(self):
        slot = Slot('a', datetime(2026, 12, 2, 9, 30))
        self.assertEqual(cell_status([(slot, False)])[0], '✓')
        self.assertEqual(cell_status([(slot, True)])[0], '×')
        self.assertEqual(cell_status([])[0], '—')

    def test_mixed_cell_selects_available_doctor(self):
        start = datetime(2026, 12, 2, 9, 30)
        booked, available = (Slot('a', start), True), (Slot('b', start), False)
        app = Desktop.__new__(Desktop)
        app.schedule = Mock()
        app.schedule.selected_entries.return_value = [booked, available]
        self.assertEqual(app.selected_slot(), available)
        app.schedule.selected_entries.return_value = [booked]
        self.assertEqual(app.selected_slot(), booked)
        app.schedule.selected_entries.return_value = []
        self.assertIsNone(app.selected_slot())


if __name__ == '__main__':
    unittest.main()
