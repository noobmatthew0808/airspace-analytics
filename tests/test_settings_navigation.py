"""Settings navigation retains every existing tool in a clear section."""
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class SettingsNavigationTests(unittest.TestCase):
    def test_settings_categories_and_server_tabs_are_nested(self):
        app = (ROOT / 'frontend/app.js').read_text(encoding='utf-8')
        markup = app[app.index('function settingsMarkup()'):app.index('function bindSettingsTabs()')]
        for category in ('overview', 'apis', 'server', 'updates', 'appstore'):
            self.assertIn("settingsTabPanel('" + category + "'", markup)
        for tab in ('network', 'readings', 'performance', 'healthchecks'):
            self.assertIn("settingsTabPanel('" + tab + "'", markup)
        self.assertIn("settingsTabsMarkup(serverStatusTabs,'server')", markup)
        self.assertIn('id="appStoreAddForm"', app)
        self.assertIn('id="appStoreEntries"', app)
        self.assertIn("['appstore','Apps','App Store Monitoring']", app)

    def test_existing_settings_controls_remain_mounted(self):
        app = (ROOT / 'frontend/app.js').read_text(encoding='utf-8')
        for control in (
            'launcherEditor', 'excludedDaysEditor', 'databaseInfo', 'networkCurrent',
            'wifiControl', 'networkHistory', 'systemPanel', 'systemRange',
            'performancePanel', 'savePerformanceSchedule', 'hcDetails', 'hcRefresh',
            'checkUpdates', 'applyUpdate', 'rollbackUpdate',
            'appStoreAddForm', 'appStoreEntries', 'settingsAdsbProviders', 'settingsSkyLink',
            'settingsReferenceSources', 'settingsTrackerProviders', 'settingsAcarsProviders',
        ):
            self.assertIn(control, app)

    def test_update_completion_waits_for_server_restart_confirmation(self):
        app = (ROOT / 'frontend/app.js').read_text(encoding='utf-8')
        backend = (ROOT / 'backend/server.py').read_text(encoding='utf-8')
        self.assertIn("status.state==='complete'", app)
        self.assertIn("status.state==='success'", app)
        self.assertIn("status.get('state')=='success'", backend)
        self.assertIn("'state':'complete'", backend)

    def test_phone_update_actions_stay_on_one_line(self):
        css = (ROOT / 'frontend/styles.css').read_text(encoding='utf-8')
        self.assertIn('.auth-box .setting-actions{flex-wrap:nowrap', css)
        self.assertIn('.auth-box .setting-actions>.btn{flex:1 1 0', css)

    def test_short_settings_tabs_fit_without_horizontal_scrolling(self):
        css = (ROOT / 'frontend/styles.css').read_text(encoding='utf-8')
        app = (ROOT / 'frontend/app.js').read_text(encoding='utf-8')
        self.assertIn('.settings-category-tabs{grid-template-columns:repeat(5,minmax(0,1fr))}', css)
        self.assertIn("['appstore','Apps','App Store Monitoring']", app)
        self.assertIn("['healthchecks','Health','Health checks']", app)

    def test_healthcheck_status_loads_directly_in_its_tab(self):
        app = (ROOT / 'frontend/app.js').read_text(encoding='utf-8')
        self.assertNotIn('healthchecksFold', app)
        self.assertIn("if(!category&&id==='healthchecks')refreshHealthchecks()", app)
        self.assertIn("serverStatusSection==='healthchecks')refreshHealthchecks()", app)


if __name__ == '__main__':
    unittest.main()
