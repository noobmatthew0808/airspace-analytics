import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import shared_settings


class AeroDataBoxShortcutMigrationTests(unittest.TestCase):
    @staticmethod
    def state(links, **extra):
        state = {
            'excluded_days': [],
            'links': links,
            'revision': 7,
            'migrated': [],
            'dates_initialized': True,
            'feeder_links_v11033': True,
            'dataero_links_v11041': True,
            'launcher_feeders_v11042': True,
            'tat_three_v11043': True,
            **extra,
        }
        return state

    def load_state(self, state):
        db = sqlite3.connect(':memory:')
        db.row_factory = sqlite3.Row
        db.execute('CREATE TABLE config(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
        db.execute('INSERT INTO config VALUES(?,?)',
                   (shared_settings.KEY, json.dumps(state)))
        return db

    def test_adds_receiver_shortcut_to_existing_card_without_overwriting_links(self):
        links = [
            {'id': 'aerodatabox', 'name': 'AeroDataBox', 'url': 'https://example.com/dashboard',
             'extraLabel': 'API docs', 'extraUrl': 'https://aerodatabox.com/api-spec'},
            {'id': 'custom', 'name': 'My custom link', 'url': 'https://example.org'},
        ]
        changed = shared_settings._migrate_aerodatabox_receivers(links)
        self.assertTrue(changed)
        self.assertEqual(links[0]['url'], 'https://example.com/dashboard')
        self.assertEqual(links[0]['extraUrl'], 'https://aerodatabox.com/api-spec')
        self.assertEqual(links[0]['thirdLabel'], 'Receiver credits')
        self.assertEqual(links[0]['thirdUrl'], 'https://aerodatabox.com/account/receivers')
        self.assertEqual(links[1]['name'], 'My custom link')
        self.assertFalse(shared_settings._migrate_aerodatabox_receivers(links))

    def test_full_existing_card_gets_a_separate_nonduplicate_credit_shortcut(self):
        links = [{'id': 'aerodatabox', 'name': 'AeroDataBox', 'url': 'https://example.com/dashboard',
                  'extraLabel': 'API docs', 'extraUrl': 'https://aerodatabox.com/api-spec',
                  'thirdLabel': 'Map', 'thirdUrl': 'https://aerodatabox.com/map'}]
        self.assertTrue(shared_settings._migrate_aerodatabox_receivers(links))
        self.assertEqual(len({row['id'] for row in links}), 2)
        self.assertEqual(links[1]['id'], 'aerodatabox-credits')
        self.assertEqual(links[1]['url'], 'https://aerodatabox.com/account/receivers')

    def test_first_homepage_sync_returns_the_new_link_without_a_revision_race(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                shared_settings.alerts, 'DB_PATH', Path(tmp) / 'alerts.sqlite3'):
            first = shared_settings.update({'action': 'migrate', 'client': 'fresh-browser-001',
                                            'excluded_days': [], 'links': [{'id': 'custom', 'name': 'Custom',
                                                                          'url': 'https://example.org'}]})
            self.assertEqual(first['links'][-1]['url'], 'https://aerodatabox.com/account/receivers')
            saved = shared_settings.update({'action': 'links', 'revision': first['revision'],
                                            'links': first['links']})
            self.assertEqual(saved['revision'], first['revision'] + 1)

    def test_load_applies_one_time_migration_and_respects_removed_shortcut(self):
        state = self.state([{'id': 'custom', 'name': 'Custom', 'url': 'https://example.org'}])
        with self.load_state(state) as db:
            loaded = shared_settings._load(db)
            self.assertEqual(loaded['revision'], 8)
            self.assertTrue(loaded['aerodatabox_receivers_v11082'])
            self.assertEqual(loaded['links'][0]['name'], 'Custom')
            self.assertEqual(loaded['links'][1]['url'], 'https://aerodatabox.com/account/receivers')
            self.assertEqual(shared_settings._load(db)['revision'], 8)

        removed = self.state([], removed_links=['id:aerodatabox'])
        with self.load_state(removed) as db:
            loaded = shared_settings._load(db)
            self.assertEqual(loaded['links'], [])
            self.assertEqual(loaded['revision'], 7)


if __name__ == '__main__':
    unittest.main()
