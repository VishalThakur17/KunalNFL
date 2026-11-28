"""Daily NFL milestones and season leaders. Python 3.10+, standard library only."""
import argparse
import csv
import html
import io
import json
import logging
import re
import os
from pathlib import Path
import smtplib
import sqlite3
import ssl
import time
from collections import defaultdict
from datetime import date, timedelta
from email.message import EmailMessage
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
METRICS = ['passing_tds', 'passing_yards', 'rushing_tds', 'rushing_yards',
           'receiving_tds', 'receiving_yards', 'def_sacks', 'def_interceptions',
           'def_tackles_solo', 'def_tackle_assists', 'special_teams_tds', 'def_tds']
LEADERS = [('QB passing touchdowns', 'QB', 'passing_tds'),
           ('QB passing yards', 'QB', 'passing_yards'),
           ('RB rushing touchdowns', 'RB', 'rushing_tds'),
           ('RB rushing yards', 'RB', 'rushing_yards'),
           ('WR receiving yards', 'WR', 'receiving_yards'),
           ('WR receiving touchdowns', 'WR', 'receiving_tds'),
           ('TE receiving yards', 'TE', 'receiving_yards'),
           ('TE receiving touchdowns', 'TE', 'receiving_tds'),
           ('Sacks', None, 'def_sacks'), ('Combined tackles', None, 'tackles'),
           ('Defensive interceptions', None, 'def_interceptions')]


def number(row, key):
    return float(row.get(key) or 0)


def kicks(row):
    return [int(x) for x in row['fg_made_list'].split(';') if x.strip()]


DAILY_CHECKS = [
    ('passing_tds', 3, 'passing touchdowns'),
    ('passing_yards', 250, 'passing yards'),
    ('rushing_yards', 150, 'rushing yards'),
    ('rushing_tds', 2, 'rushing touchdowns'),
    ('receptions', 7, 'receptions'),
    ('receiving_tds', 2, 'receiving touchdowns'),
    ('def_sacks', 3, 'sacks'),
    ('receiving_yards', 150, 'receiving yards'),
    ('def_interceptions', 2, 'defensive interceptions'),
]
DAILY_CATEGORIES = [label for _, _, label in DAILY_CHECKS] + ['touchdowns scored', 'made field goals']


def categorized_milestones(row):
    found = [(label, f'{number(row, key):g} {label}') for key, minimum, label in DAILY_CHECKS
             if number(row, key) >= minimum and (key != 'passing_tds' or row['position'] == 'QB')]
    scored = sum(number(row, key) for key in
                 ['rushing_tds', 'receiving_tds', 'special_teams_tds', 'def_tds'])
    if scored >= 2:
        found.append(('touchdowns scored', f'{scored:g} touchdowns scored'))
    found.extend(('made field goals', f'{distance}-yard made field goal')
                 for distance in kicks(row) if distance >= 55)
    return found


def milestones(row):
    return [value for _, value in categorized_milestones(row)]


def read_csv(source):
    if not source.startswith('https://'):
        return list(csv.DictReader(Path(source).read_text(encoding='utf-8-sig').splitlines()))
    for attempt in range(3):
        try:
            with urlopen(source, timeout=90) as response:
                return list(csv.DictReader(io.StringIO(response.read().decode('utf-8-sig'))))
        except Exception:
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def validate(rows, required, label):
    if not rows or not required.issubset(rows[0]):
        raise ValueError(f'{label}: empty data or missing required columns: {sorted(required)}')


def report(rows, new_ids, games, season, cutoff, postseason):
    lines = [f'NFL report — {season} season through {cutoff}',
             '', 'GAME MILESTONES']
    matches = defaultdict(list)
    for row in rows:
        if row['game_id'] not in new_ids:
            continue
        game = games[row['game_id']]
        opponent = game['away_team'] if row['team'] == game['home_team'] else game['home_team']
        for category, value in categorized_milestones(row):
            amount = float(value.split()[0].removesuffix('-yard'))
            matches[category].append((amount, row['player_display_name'], row['team'], opponent, value))
    for category in DAILY_CATEGORIES:
        if matches.get(category):
            lines.extend(['', category.title()])
            for amount, name, team, opponent, value in sorted(matches[category], key=lambda x: (-x[0], x[1].casefold(), x[2])):
                lines.append(f"  {name} ({team}) vs {opponent}: {value}")
    totals = {}
    longest = []
    for row in rows:
        pid = row['player_id']
        if pid not in totals:
            totals[pid] = dict(name=row['player_display_name'], position=row['position'],
                               teams=set(), games=set(), values=defaultdict(float))
        player = totals[pid]
        player['teams'].add(row['team'])
        player['games'].add(row['game_id'])
        for key in METRICS:
            player['values'][key] += number(row, key)
        player['values']['tackles'] += number(row, 'def_tackles_solo') + number(row, 'def_tackle_assists')
        for distance in kicks(row):
            longest.append((distance, row['player_display_name'], row['team'], games[row['game_id']]['gameday']))
    lines.extend(['', 'SEASON LEADERS'])
    for title, position, key in LEADERS:
        eligible = [p for p in totals.values() if (not position or p['position'] == position)
                    and p['values'][key] > 0]
        eligible.sort(key=lambda p: (-p['values'][key] / len(p['games']), p['name']))
        if not eligible:
            continue
        lines.append('\n' + title + ' per game')
        for rank, player in enumerate(eligible[:5], 1):
            lines.append(f"  {rank}. {player['name']} ({'/'.join(sorted(player['teams']))}): {player['values'][key] / len(player['games']):.2f} per game")
    if longest:
        lines.append('\nThree longest made field goals (individual kicks)')
    for rank, (distance, name, team, day) in enumerate(sorted(longest, key=lambda k: (-k[0], k[1], k[3]))[:3], 1):
        lines.append(f'  {rank}. {name} ({team}): {distance} yards on {day}')
    return '\n'.join(lines)



def report_html(body):
    """Escape report text and emphasize only team-and-score game headings."""
    heading = re.compile(r'^[A-Z0-9]+ \d+ at [A-Z0-9]+ \d+$')
    return '\n'.join('<strong>' + html.escape(line) + '</strong>'
                     if heading.fullmatch(line) else html.escape(line)
                     for line in body.split('\n'))


def send_report(body, config, subject):
    sender = config.get('gmail_sender', '')
    recipients = config.get('recipients', [])
    password = (config.get('gmail_app_password') or os.environ.get('NFL_GMAIL_APP_PASSWORD', '')).replace(' ', '')
    if not sender or not recipients or not password:
        raise ValueError('Set gmail_sender, recipients and gmail_app_password (or NFL_GMAIL_APP_PASSWORD) before sending.')
    if not isinstance(recipients, list):
        raise ValueError('recipients must be a JSON list of email addresses')
    message = EmailMessage()
    message['From'], message['To'], message['Subject'] = sender, ', '.join(recipients), subject
    message.set_content(body)
    message.add_alternative('<html><body><div style="white-space:pre-wrap;font-family:Arial,Helvetica,sans-serif;font-size:12pt;line-height:1.5">'
                            + report_html(body) + '</div></body></html>', subtype='html')
    with smtplib.SMTP_SSL('smtp.gmail.com', 465, context=ssl.create_default_context(), timeout=60) as smtp:
        smtp.login(sender, password)
        smtp.send_message(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=ROOT / 'config.json')
    parser.add_argument('--date', type=date.fromisoformat, help='Game date to check (default: yesterday, Eastern time)')
    parser.add_argument('--season', type=int)
    parser.add_argument('--send', action='store_true', help='Send email and mark included games delivered')
    parser.add_argument('--resend', action='store_true', help='Include already emailed games for the selected date; use --send to email')
    parser.add_argument('--stats-file', help='Local CSV for offline verification')
    parser.add_argument('--games-file', help='Local schedule CSV for offline verification')
    args = parser.parse_args()
    config = json.loads(args.config.read_text())
    if args.date:
        cutoff = args.date
    else:
        # Windows may not have an IANA database; use the Windows Eastern time zone via PowerShell.
        import subprocess
        value = subprocess.check_output(['powershell', '-NoProfile', '-Command',
            "[TimeZoneInfo]::ConvertTimeBySystemTimeZoneId([DateTime]::UtcNow, 'Eastern Standard Time').ToString('yyyy-MM-dd')"], text=True).strip()
        cutoff = date.fromisoformat(value) - timedelta(days=1)
    season = args.season or (cutoff.year if cutoff.month >= 8 else cutoff.year - 1)
    postseason = config.get('include_postseason', False)
    data_dir = ROOT / 'data'
    data_dir.mkdir(exist_ok=True)
    allowed = {'REG', 'WC', 'DIV', 'CON', 'SB'} if postseason else {'REG'}
    schedule = read_csv(args.games_file or 'https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv')
    validate(schedule, {'game_id', 'season', 'game_type', 'gameday', 'home_score', 'away_score'}, 'Schedule')
    games = {g['game_id']: g for g in schedule if int(g['season']) == season
             and g['game_type'] in allowed and g['gameday'] <= cutoff.isoformat()
             and g['home_score'] != '' and g['away_score'] != ''}
    daily_ids = {gid for gid, game in games.items() if game['gameday'] == cutoff.isoformat()}
    if not daily_ids:
        logging.info('No completed games on %s; no email.', cutoff)
        return
    stats = read_csv(args.stats_file or f'https://github.com/nflverse/nflverse-data/releases/download/stats_player/stats_player_week_{season}.csv')
    validate(stats, set(METRICS) | {'receptions', 'player_id', 'player_display_name', 'position', 'team', 'game_id', 'fg_made_list', 'season'}, 'Player stats')
    stats = [r for r in stats if r['game_id'] in games and int(r['season']) == season]
    coverage = defaultdict(set)
    for row in stats:
        coverage[row['game_id']].add(row['team'])
    ready = {gid for gid, game in games.items() if {game['home_team'], game['away_team']} <= coverage[gid]}
    pending = set(games) - ready
    if pending:
        raise ValueError(f'Stats not yet published for both teams in {len(pending)} completed games. Retry later; no email sent.')
    data_dir = ROOT / 'data'
    data_dir.mkdir(exist_ok=True)
    with sqlite3.connect(data_dir / 'nfl.sqlite3', timeout=30) as db:
        db.execute('CREATE TABLE IF NOT EXISTS games (game_id TEXT PRIMARY KEY, stats TEXT NOT NULL, sent INTEGER NOT NULL DEFAULT 0)')
        for gid in ready:
            payload = json.dumps([r for r in stats if r['game_id'] == gid])
            db.execute('INSERT INTO games(game_id, stats) VALUES (?, ?) ON CONFLICT(game_id) DO UPDATE SET stats=excluded.stats', (gid, payload))
        db.commit()
        # Hold a write lock while delivering to prevent overlapping scheduled sends.
        db.execute('BEGIN IMMEDIATE')
        delivered = {row[0] for row in db.execute('SELECT game_id FROM games WHERE sent=1')}
        new_ids = daily_ids if args.resend or not args.send else daily_ids - delivered
        if not new_ids:
            logging.info('Games on %s were already emailed; no duplicate sent. Use --send --resend to email again.', cutoff)
            return
        body = report(stats, new_ids, games, season, cutoff, postseason)
        (data_dir / 'latest-report.txt').write_text(body, encoding='utf-8')
        (data_dir / 'latest-report.html').write_text('<meta charset="utf-8"><div style="white-space:pre-wrap;font-family:Arial,Helvetica,sans-serif;font-size:12pt;line-height:1.5">' + report_html(body) + '</div>', encoding='utf-8')
        if args.send:
            send_report(body, config, f'NFL stats: {season} season through {cutoff}')
            db.executemany('UPDATE games SET sent=1 WHERE game_id=?', [(gid,) for gid in new_ids])
            db.commit()
            logging.info('Report sent for %s games.', len(new_ids))
        else:
            logging.info('Preview saved to %s; no email sent.', data_dir / 'latest-report.html')


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    try:
        main()
    except Exception as exc:
        logging.error('%s: %s', type(exc).__name__, exc)
        raise SystemExit(1)
