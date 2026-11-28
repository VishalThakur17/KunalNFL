import unittest
import json
import tempfile
from pathlib import Path
from unittest.mock import patch
from nfl_report import METRICS, milestones, report, main


def player(**changes):
    row = dict.fromkeys(METRICS, '0')
    row.update(player_id='1', player_display_name='Example Player', position='QB',
               team='AAA', game_id='g1', fg_made_list='')
    row.update(changes)
    return row


class ReportTests(unittest.TestCase):
    def test_season_ranks_averages_and_includes_zero_stat_games(self):
        games = {g: dict(gameday='2025-09-07', away_team='AAA', home_team='BBB')
                 for g in ['g1', 'g2']}
        rows = [player(player_id='1', player_display_name='Total leader', passing_yards='400'),
                player(player_id='1', player_display_name='Total leader', game_id='g2'),
                player(player_id='2', player_display_name='Average leader', passing_yards='300')]
        text = report(rows, set(), games, 2025, '2025-09-07', False)
        self.assertLess(text.index('Average leader (AAA): 300.00 per game'),
                        text.index('Total leader (AAA): 200.00 per game'))


    def test_game_headings_are_bold_and_other_text_is_escaped(self):
        result = __import__("nfl_report").report_html('AAA 100 at BBB 90\nPoints\n  Player: 30 points\n<script>')
        self.assertIn('<strong>AAA 100 at BBB 90</strong>', result)
        self.assertIn('\nPoints\n', result)
        self.assertNotIn('<strong>Points', result)
        self.assertIn('&lt;script&gt;', result)


    def test_daily_categories_are_grouped_by_game_and_ranked_numerically(self):
        games = {gid: dict(gameday='2025-09-07', away_team=away, home_team='BBB',
                           away_score='20', home_score='10')
                 for gid, away in [('g1', 'AAA'), ('g2', 'CCC')]}
        rows = [player(player_display_name='Alpha', passing_yards='250', fg_made_list='55;60'),
                player(player_display_name='Zulu', passing_yards='400'),
                player(player_display_name='Other game', game_id='g2', passing_yards='500')]
        daily = report(rows, {'g1', 'g2'}, games, 2025, '2025-09-07', False).split('SEASON LEADERS')[0]
        passing = daily.split('Passing Yards')[1].split('Made Field Goals')[0]
        self.assertLess(passing.index('Other game'), passing.index('Zulu'))
        self.assertLess(passing.index('Zulu'), passing.index('Alpha'))
        self.assertLess(daily.index('60-yard'), daily.index('55-yard'))
        self.assertIn('Other game (AAA) vs BBB: 500 passing yards', passing)
        self.assertNotIn(' at ', daily)
        self.assertNotIn('Receptions', daily)

    def test_day_without_games_skips_stats_and_email(self):
        schedule = [dict(game_id='old', season='2025', game_type='REG',
                         gameday='2025-09-07', home_score='10', away_score='20')]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = root / 'config.json'
            config.write_text(json.dumps({}))
            with patch('nfl_report.ROOT', root), patch('nfl_report.read_csv', return_value=schedule) as read, \
                 patch('nfl_report.send_report') as send, \
                 patch('sys.argv', ['nfl_report.py', '--config', str(config), '--date', '2025-09-08', '--send']):
                main()
                self.assertEqual(read.call_count, 1)
                send.assert_not_called()

    def test_inclusive_thresholds_and_half_sacks(self):
        row = player(passing_tds='3', passing_yards='250', rushing_yards='150',
                     receiving_tds='2', receiving_yards='150', def_sacks='3',
                     def_interceptions='2', fg_made_list='54;55;60')
        hits = milestones(row)
        self.assertEqual(len(hits), 10)
        self.assertFalse(any('54-yard' in h for h in hits))
        self.assertFalse(any('sacks' in h for h in milestones(player(def_sacks='2.5'))))

    def test_scored_touchdowns_exclude_passing(self):
        self.assertFalse(any('scored' in h for h in milestones(player(passing_tds='4'))))
        self.assertIn('2 touchdowns scored', milestones(player(rushing_tds='1', receiving_tds='1')))

    def test_season_aggregation_traded_player_and_kick_order(self):
        games = {g: dict(gameday='2025-09-07', away_team='AAA', home_team='BBB',
                         away_score='20', home_score='10') for g in ['g1', 'g2']}
        rows = [player(passing_yards='250', def_sacks='1.5', fg_made_list='55;60'),
                player(game_id='g2', team='BBB', passing_yards='300', def_sacks='2', fg_made_list='62')]
        text = report(rows, {'g2'}, games, 2025, '2025-09-07', False)
        self.assertIn('Example Player (AAA/BBB): 275.00 per game', text)
        self.assertIn('Example Player (AAA/BBB): 1.75 per game', text)
        self.assertLess(text.index('62 yards'), text.index('60 yards'))
        daily = text.split('GAME MILESTONES')[1].split('SEASON LEADERS')[0]
        self.assertIn('Example Player (BBB) vs AAA: 300 passing yards', daily)
        self.assertNotIn('Example Player (AAA)', daily)
        self.assertNotIn('AAA 20 at BBB 10', daily)
        self.assertNotIn('2025-09-07:', daily)


if __name__ == '__main__':
    unittest.main()
