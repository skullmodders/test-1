
import os
import json
import uuid
import random
import sqlite3
import logging
from datetime import datetime
from flask import request, jsonify, render_template
from anticheat import create_verification_app

PORT = int(os.environ.get("PORT", 8000))
DB_PATH = os.environ.get("DB_PATH", "/data/bot_database.db")
BOT_USERNAME = os.environ.get("BOT_USERNAME", "NeturalPredictorbot")

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logging.info("🚀 Starting Railway web server...")
logging.info(f"📂 DB_PATH: {DB_PATH}")
logging.info(f"🤖 BOT_USERNAME: {BOT_USERNAME}")

app = create_verification_app(DB_PATH=DB_PATH, BOT_USERNAME=BOT_USERNAME)


def _db():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def _json_load(value, default=None):
    if value is None:
        return default
    try:
        return json.loads(value)
    except Exception:
        return value


def _get_setting(cur, key, default=None):
    cur.execute("SELECT value FROM settings WHERE key=?", (key,))
    row = cur.fetchone()
    if not row:
        return default
    return _json_load(row[0], default)


def _ensure_tables(cur):
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS mine_games (
            game_id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            bet_amount REAL NOT NULL,
            mine_count INTEGER NOT NULL,
            mine_positions TEXT NOT NULL,
            revealed_tiles TEXT DEFAULT '[]',
            status TEXT DEFAULT 'active',
            multiplier REAL DEFAULT 1.0,
            payout REAL DEFAULT 0.0,
            created_at TEXT,
            updated_at TEXT
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS game_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            game_key TEXT,
            bet_amount REAL DEFAULT 0,
            reward_amount REAL DEFAULT 0,
            outcome TEXT,
            round_meta TEXT,
            created_at TEXT
        )
        """
    )


def _calc_mult(revealed, mines, house_edge=0.03):
    if revealed <= 0:
        return 1.0
    gems = 25 - mines
    prob = 1.0
    for i in range(revealed):
        prob *= (gems - i) / (25 - i)
    if prob <= 0:
        return 1.0
    return round(max(1.0, (1.0 - house_edge) / prob), 4)


def _pick_mines(count):
    idx = list(range(25))
    random.shuffle(idx)
    return sorted(idx[:count])


def _user_row(cur, user_id):
    cur.execute("SELECT * FROM users WHERE user_id=?", (int(user_id),))
    return cur.fetchone()



def _clamp(value, low, high):
    return max(low, min(high, value))


@app.route("/debug")
def debug_info():
    return {"status": "running", "db_path": DB_PATH, "bot": BOT_USERNAME}


@app.route("/ping")
def ping():
    return "pong"


@app.route('/mine')
@app.route('/mine/')
@app.route('/mines')
@app.route('/mines/')
def mine_page():
    uid = request.args.get('uid', '0')
    return render_template('mine.html', uid=uid, bot_username=BOT_USERNAME)


@app.route('/api/mine/me')
def api_mine_me():
    user_id = int(request.args.get('uid') or request.args.get('user_id') or 0)
    if user_id <= 0:
        return jsonify({'ok': False, 'error': 'Invalid user'}), 400
    conn = _db()
    cur = conn.cursor()
    _ensure_tables(cur)
    user = _user_row(cur, user_id)
    games_enabled = bool(_get_setting(cur, 'games_enabled', True))
    mines_enabled = bool(_get_setting(cur, 'mines_game_enabled', True))
    min_bet = float(_get_setting(cur, 'mines_min_bet', 1) or 1)
    max_bet = float(_get_setting(cur, 'mines_max_bet', 50) or 50)
    conn.close()
    if not user:
        return jsonify({'ok': False, 'error': 'User not found'}), 404
    return jsonify({
        'ok': True,
        'user_id': user_id,
        'balance': round(float(user['balance'] or 0), 2),
        'games_enabled': games_enabled,
        'mines_game_enabled': mines_enabled,
        'min_bet': min_bet,
        'max_bet': max_bet,
    })


@app.route('/api/mine/start', methods=['POST'])
def api_mine_start():
    data = request.get_json(silent=True) or {}
    user_id = int(data.get('uid') or data.get('user_id') or 0)
    bet = round(float(data.get('bet') or 0), 2)
    mine_count = int(data.get('mines') or 3)
    if user_id <= 0:
        return jsonify({'ok': False, 'error': 'Invalid user'}), 400
    conn = _db()
    cur = conn.cursor()
    _ensure_tables(cur)
    user = _user_row(cur, user_id)
    if not user:
        conn.close()
        return jsonify({'ok': False, 'error': 'User not found'}), 404

    if not bool(_get_setting(cur, 'games_enabled', True)) or not bool(_get_setting(cur, 'mines_game_enabled', True)):
        conn.close()
        return jsonify({'ok': False, 'error': 'Game disabled by admin'}), 400

    min_bet = float(_get_setting(cur, 'mines_min_bet', 1) or 1)
    max_bet = float(_get_setting(cur, 'mines_max_bet', 50) or 50)
    if bet < min_bet or bet > max_bet:
        conn.close()
        return jsonify({'ok': False, 'error': f'Bet must be between ₹{min_bet} and ₹{max_bet}'}), 400
    if mine_count < 1 or mine_count > 24:
        conn.close()
        return jsonify({'ok': False, 'error': 'Invalid mine count'}), 400
    balance = round(float(user['balance'] or 0), 2)
    if balance < bet:
        conn.close()
        return jsonify({'ok': False, 'error': 'Insufficient balance'}), 400

    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    new_balance = round(balance - bet, 2)
    game_id = uuid.uuid4().hex
    mines = _pick_mines(mine_count)
    cur.execute("UPDATE users SET balance=?, last_active_at=? WHERE user_id=?", (new_balance, now, user_id))
    cur.execute(
        "INSERT INTO mine_games (game_id, user_id, bet_amount, mine_count, mine_positions, revealed_tiles, status, multiplier, payout, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (game_id, user_id, bet, mine_count, json.dumps(mines), json.dumps([]), 'active', 1.0, 0.0, now, now)
    )
    conn.commit()
    conn.close()
    return jsonify({'ok': True, 'game_id': game_id, 'balance': new_balance})


@app.route('/api/mine/reveal', methods=['POST'])
def api_mine_reveal():
    data = request.get_json(silent=True) or {}
    user_id = int(data.get('uid') or data.get('user_id') or 0)
    game_id = str(data.get('game_id') or '').strip()
    tile = int(data.get('tile')) if data.get('tile') is not None else -1
    if user_id <= 0 or not game_id or tile < 0 or tile > 24:
        return jsonify({'ok': False, 'error': 'Invalid request'}), 400

    conn = _db()
    cur = conn.cursor()
    _ensure_tables(cur)
    cur.execute("SELECT * FROM mine_games WHERE game_id=? AND user_id=?", (game_id, user_id))
    game = cur.fetchone()
    if not game:
        conn.close()
        return jsonify({'ok': False, 'error': 'Game not found'}), 404
    if game['status'] != 'active':
        conn.close()
        return jsonify({'ok': False, 'error': 'Game already finished'}), 400

    mines = set(_json_load(game['mine_positions'], []))
    revealed = _json_load(game['revealed_tiles'], []) or []
    if tile in revealed:
        conn.close()
        return jsonify({'ok': False, 'error': 'Tile already revealed'}), 400

    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    if tile in mines:
        meta = {'source': 'web', 'mines': sorted(mines), 'revealed': revealed, 'game_id': game_id}
        cur.execute("UPDATE mine_games SET status='lost', updated_at=? WHERE game_id=?", (now, game_id))
        cur.execute(
            "INSERT INTO game_history (user_id, game_key, bet_amount, reward_amount, outcome, round_meta, created_at) VALUES (?,?,?,?,?,?,?)",
            (user_id, 'mines', float(game['bet_amount'] or 0), 0.0, 'lose', json.dumps(meta), now)
        )
        conn.commit()
        user = _user_row(cur, user_id)
        balance = round(float(user['balance'] or 0), 2) if user else 0.0
        conn.close()
        return jsonify({'ok': True, 'result': 'mine', 'balance': balance, 'mines': sorted(mines)})

    revealed.append(tile)
    multiplier = _calc_mult(len(revealed), int(game['mine_count']))
    payout = round(float(game['bet_amount'] or 0) * multiplier, 2)
    cur.execute(
        "UPDATE mine_games SET revealed_tiles=?, multiplier=?, payout=?, updated_at=? WHERE game_id=?",
        (json.dumps(revealed), multiplier, payout, now, game_id)
    )
    conn.commit()
    user = _user_row(cur, user_id)
    balance = round(float(user['balance'] or 0), 2) if user else 0.0
    conn.close()
    return jsonify({'ok': True, 'result': 'gem', 'multiplier': multiplier, 'payout': payout, 'revealed_count': len(revealed), 'balance': balance})


@app.route('/api/mine/cashout', methods=['POST'])
def api_mine_cashout():
    data = request.get_json(silent=True) or {}
    user_id = int(data.get('uid') or data.get('user_id') or 0)
    game_id = str(data.get('game_id') or '').strip()
    if user_id <= 0 or not game_id:
        return jsonify({'ok': False, 'error': 'Invalid request'}), 400

    conn = _db()
    cur = conn.cursor()
    _ensure_tables(cur)
    cur.execute("SELECT * FROM mine_games WHERE game_id=? AND user_id=?", (game_id, user_id))
    game = cur.fetchone()
    if not game:
        conn.close()
        return jsonify({'ok': False, 'error': 'Game not found'}), 404
    if game['status'] != 'active':
        conn.close()
        return jsonify({'ok': False, 'error': 'Game already finished'}), 400

    payout = round(float(game['payout'] or 0), 2)
    if payout <= 0:
        conn.close()
        return jsonify({'ok': False, 'error': 'Reveal at least one gem first'}), 400

    user = _user_row(cur, user_id)
    balance = round(float(user['balance'] or 0), 2)
    new_balance = round(balance + payout, 2)
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    meta = {
        'source': 'web',
        'revealed': _json_load(game['revealed_tiles'], []),
        'multiplier': float(game['multiplier'] or 1),
        'game_id': game_id,
    }
    cur.execute("UPDATE users SET balance=?, last_active_at=? WHERE user_id=?", (new_balance, now, user_id))
    cur.execute("UPDATE mine_games SET status='cashed_out', updated_at=? WHERE game_id=?", (now, game_id))
    cur.execute(
        "INSERT INTO game_history (user_id, game_key, bet_amount, reward_amount, outcome, round_meta, created_at) VALUES (?,?,?,?,?,?,?)",
        (user_id, 'mines', float(game['bet_amount'] or 0), payout, 'win', json.dumps(meta), now)
    )
    conn.commit()
    conn.close()
    return jsonify({'ok': True, 'payout': payout, 'balance': new_balance})


@app.route('/api/mine/play', methods=['POST'])
def api_mine_play_compat():
    data = request.get_json(silent=True) or {}
    data.setdefault('uid', data.get('user_id'))
    data.setdefault('mines', int(data.get('mines') or 3))
    return api_mine_start()


@app.route('/api/mine/history/<int:user_id>')
def api_mine_history(user_id):
    conn = _db()
    cur = conn.cursor()
    _ensure_tables(cur)
    cur.execute('SELECT game_key, bet_amount, reward_amount, outcome, created_at FROM game_history WHERE user_id=? ORDER BY id DESC LIMIT 20', (user_id,))
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return jsonify({'ok': True, 'items': rows})



@app.route('/api/dice/me')
def api_dice_me():
    user_id = int(request.args.get('uid') or request.args.get('user_id') or 0)
    if user_id <= 0:
        return jsonify({'ok': False, 'error': 'Invalid user'}), 400
    conn = _db()
    cur = conn.cursor()
    _ensure_tables(cur)
    user = _user_row(cur, user_id)
    if not user:
        conn.close()
        return jsonify({'ok': False, 'error': 'User not found'}), 404
    return jsonify({
        'ok': True,
        'balance': round(float(user['balance'] or 0), 2),
        'games_enabled': bool(_get_setting(cur, 'games_enabled', True)),
        'dice_duel_enabled': bool(_get_setting(cur, 'dice_duel_enabled', True)),
        'min_bet': float(_get_setting(cur, 'dice_duel_min_bet', 1) or 1),
        'max_bet': float(_get_setting(cur, 'dice_duel_max_bet', 100) or 100),
        'reward_multiplier': float(_get_setting(cur, 'dice_duel_reward_multiplier', 1.9) or 1.9),
    })


@app.route('/api/dice/play', methods=['POST'])
def api_dice_play():
    data = request.get_json(silent=True) or {}
    user_id = int(data.get('uid') or data.get('user_id') or 0)
    bet = round(float(data.get('bet') or 0), 2)
    if user_id <= 0:
        return jsonify({'ok': False, 'error': 'Invalid user'}), 400
    conn = _db()
    cur = conn.cursor()
    _ensure_tables(cur)
    user = _user_row(cur, user_id)
    if not user:
        conn.close()
        return jsonify({'ok': False, 'error': 'User not found'}), 404
    if not bool(_get_setting(cur, 'games_enabled', True)) or not bool(_get_setting(cur, 'dice_duel_enabled', True)):
        conn.close()
        return jsonify({'ok': False, 'error': 'Dice Duel is disabled by admin'}), 400
    min_bet = float(_get_setting(cur, 'dice_duel_min_bet', 1) or 1)
    max_bet = float(_get_setting(cur, 'dice_duel_max_bet', 100) or 100)
    if bet < min_bet or bet > max_bet:
        conn.close()
        return jsonify({'ok': False, 'error': f'Bet must be between ₹{min_bet:.2f} and ₹{max_bet:.2f}'}), 400
    balance = round(float(user['balance'] or 0), 2)
    if balance < bet:
        conn.close()
        return jsonify({'ok': False, 'error': 'Insufficient balance'}), 400
    win_ratio = int(_get_setting(cur, 'dice_duel_win_ratio', 48) or 48)
    multiplier = float(_get_setting(cur, 'dice_duel_reward_multiplier', 1.9) or 1.9)
    player_roll = random.randint(1, 6)
    bot_roll = random.randint(1, 6)
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    balance = round(balance - bet, 2)
    reward = 0.0
    outcome = 'lose'
    if player_roll > bot_roll or (player_roll == bot_roll and random.randint(1, 100) <= _clamp(win_ratio, 0, 100)):
        reward = round(bet * multiplier, 2)
        balance = round(balance + reward, 2)
        outcome = 'win'
    cur.execute("UPDATE users SET balance=?, last_active_at=? WHERE user_id=?", (balance, now, user_id))
    cur.execute(
        "INSERT INTO game_history (user_id, game_key, bet_amount, reward_amount, outcome, round_meta, created_at) VALUES (?,?,?,?,?,?,?)",
        (user_id, 'dice_duel', bet, reward, outcome, json.dumps({'player_roll': player_roll, 'bot_roll': bot_roll, 'source': 'web'}), now)
    )
    conn.commit()
    conn.close()
    return jsonify({'ok': True, 'balance': balance, 'reward': reward, 'outcome': outcome, 'player_roll': player_roll, 'bot_roll': bot_roll, 'profit': round(reward - bet, 2) if reward else round(-bet, 2)})


@app.errorhandler(404)
def not_found(e):
    return {"error": "Not Found", "message": "Invalid route"}, 404


@app.errorhandler(500)
def server_error(e):
    logging.exception("Web server error: %s", e)
    return {"error": "Server Error", "message": "Something went wrong"}, 500


if __name__ == "__main__":
    logging.info(f"🌐 Running on port {PORT}")
    app.run(host="0.0.0.0", port=PORT)
