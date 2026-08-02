import os
import random
import sqlite3
import logging
from datetime import datetime, timedelta
from typing import List, Set, Dict, Tuple, Optional
from collections import defaultdict

from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler
from dotenv import load_dotenv

# TEMP: verbose logging to diagnose Socket Mode connection drops.
# Remove once /pairup is confirmed working reliably.
logging.basicConfig(level=logging.INFO)
logging.getLogger("slack_sdk.socket_mode").setLevel(logging.DEBUG)

# ---------------------------
# Load environment variables
# ---------------------------
load_dotenv()
SLACK_BOT_TOKEN = os.getenv("SLACK_BOT_TOKEN")
SLACK_APP_TOKEN = os.getenv("SLACK_APP_TOKEN")
SLACK_SIGNING_SECRET = os.getenv("SLACK_SIGNING_SECRET")
DB_PATH = os.getenv("DB_PATH", "pairings.db")

# Configuration
LOOKBACK_DAYS = 28  # 4 weeks
COFFEE_CHANNEL_ID = os.getenv("COFFEE_CHANNEL_ID", "C0BKTSZKSJH")

# ---------------------------
# Initialize Slack App
# ---------------------------
app = App(
    token=SLACK_BOT_TOKEN,
    signing_secret=SLACK_SIGNING_SECRET
)


def init_db():
    """Initialize database schema with proper indexes"""
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS pairings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            partner_id TEXT NOT NULL,
            channel_id TEXT NOT NULL,
            paired_at TIMESTAMP NOT NULL,
            requested_by TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_user_recent
        ON pairings(user_id, paired_at)
    """)

    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_channel_recent
        ON pairings(channel_id, paired_at)
    """)

    conn.commit()
    conn.close()


def get_recent_pairings(channel_id: str, lookback_days: int = LOOKBACK_DAYS) -> Dict[str, Set[str]]:
    """
    Get recent pairing history for all users in a channel.
    Returns dict mapping user_id -> set of recent partner_ids
    """
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    cutoff_date = datetime.now() - timedelta(days=lookback_days)

    cur.execute("""
        SELECT user_id, partner_id
        FROM pairings
        WHERE channel_id = ?
        AND paired_at > ?
    """, (channel_id, cutoff_date.isoformat()))

    recent_pairs = defaultdict(set)
    for user_id, partner_id in cur.fetchall():
        recent_pairs[user_id].add(partner_id)

    conn.close()
    return recent_pairs


def save_pairings(channel_id: str, requested_by: str, pairs: List[List[str]]):
    """
    Save pairing results to database. Stores bidirectional relationships.
    """
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    paired_at = datetime.now().isoformat()

    # Store each pairing bidirectionally for easy lookups
    for pair in pairs:
        for user_id in pair:
            # Store relationship with each partner in the group
            for partner_id in pair:
                if user_id != partner_id:
                    cur.execute("""
                        INSERT INTO pairings (user_id, partner_id, channel_id, paired_at, requested_by)
                        VALUES (?, ?, ?, ?, ?)
                    """, (user_id, partner_id, channel_id, paired_at, requested_by))

    conn.commit()
    conn.close()


def find_valid_pairing(members: List[str], recent_pairings: Dict[str, Set[str]]) -> Optional[List[List[str]]]:
    """
    Find valid pairing that avoids recent pairs using backtracking.
    Returns list of pairs/groups, or None if impossible.
    """
    members = members.copy()
    random.shuffle(members)

    def can_pair(user1: str, user2: str) -> bool:
        """Check if two users can be paired (haven't paired recently)"""
        return user2 not in recent_pairings.get(user1, set())

    def backtrack(remaining: List[str], current_groups: List[List[str]]) -> Optional[List[List[str]]]:
        """Recursively try to build valid pairing"""
        if len(remaining) == 0:
            return current_groups

        if len(remaining) == 1:
            # Single person left - add to last group if it's size 2
            if current_groups and len(current_groups[-1]) == 2:
                return current_groups[:-1] + [current_groups[-1] + [remaining[0]]]
            # Otherwise this person is unpaired
            return current_groups + [[remaining[0]]]

        # Try pairing first person with each other person
        first = remaining[0]
        rest = remaining[1:]

        for i, candidate in enumerate(rest):
            if can_pair(first, candidate):
                # Try this pairing
                new_pair = [first, candidate]
                new_remaining = rest[:i] + rest[i + 1:]
                result = backtrack(new_remaining, current_groups + [new_pair])
                if result is not None:
                    return result

        # No valid pairing found, return None
        return None

    result = backtrack(members, [])

    # If strict matching failed, fall back to best-effort
    if result is None:
        result = generate_best_effort_pairing(members, recent_pairings)

    return result


def generate_best_effort_pairing(members: List[str], recent_pairings: Dict[str, Set[str]]) -> List[List[str]]:
    """
    Generate pairing with scoring - prefer people who haven't paired recently.
    Falls back when strict constraint satisfaction is impossible.
    """
    members = members.copy()
    random.shuffle(members)
    groups = []

    def pairing_score(user1: str, user2: str) -> int:
        """Higher score = better pairing (haven't paired recently)"""
        if user2 in recent_pairings.get(user1, set()):
            return 0
        return 1

    while len(members) >= 2:
        if len(members) == 3:
            # Make a group of 3
            groups.append(members[:])
            members.clear()
            break

        # Pick first person and find best partner
        first = members[0]
        rest = members[1:]

        # Score all potential partners
        scored_partners = [(pairing_score(first, p), random.random(), p) for p in rest]
        scored_partners.sort(reverse=True)

        # Pick best scoring partner
        _, _, best_partner = scored_partners[0]

        groups.append([first, best_partner])
        members.remove(first)
        members.remove(best_partner)

    # Handle single leftover person
    if len(members) == 1:
        if groups:
            # Add to last group
            groups[-1].append(members[0])
        else:
            # Edge case: only 1 person total
            groups.append([members[0]])

    return groups


def get_active_members(client, channel_id: str, bot_id: str) -> List[str]:
    """
    Fetch active members from channel, excluding bots and deactivated users.

    Uses one paginated users_list() call instead of one users_info() call per
    channel member - the per-member version can tie up a listener thread for
    a long time (and trip Slack rate limits) on larger channels, which is
    enough to blow past the 3s slash-command ack window.
    """
    member_ids: List[str] = []
    cursor = None
    while True:
        result = client.conversations_members(channel=channel_id, cursor=cursor, limit=200)
        member_ids.extend(result["members"])
        cursor = result.get("response_metadata", {}).get("next_cursor")
        if not cursor:
            break

    print(f"Total members in channel: {len(member_ids)}")

    users_by_id: Dict[str, dict] = {}
    cursor = None
    while True:
        result = client.users_list(cursor=cursor, limit=200)
        for user in result["members"]:
            users_by_id[user["id"]] = user
        cursor = result.get("response_metadata", {}).get("next_cursor")
        if not cursor:
            break

    active_members = []
    for user_id in member_ids:
        if user_id == bot_id:
            continue

        user = users_by_id.get(user_id)
        if user is None:
            print(f"No user record found for {user_id}, skipping")
            continue

        if (user.get("is_bot", False) or
                user.get("deleted", False) or
                user.get("is_restricted", False)):
            continue

        active_members.append(user_id)

    return active_members


# ---------------------------
# Slash Command: /pair
# ---------------------------
@app.command("/pair")
def handle_pairup(ack, body, client):
    channel_id = body["channel_id"]
    requested_by = body["user_id"]
    acknowledged = False

    try:
        if channel_id != COFFEE_CHANNEL_ID:
            ack("This command is meant for the #random-coffee channel")
            return

        ack()  # Acknowledge after validation
        acknowledged = True

        # Get bot ID
        bot_id = client.auth_test()["user_id"]

        # Fetch active members
        members = get_active_members(client, channel_id, bot_id)

        print(f"Active members: {members}, count: {len(members)}")
        if len(members) < 2:
            client.chat_postMessage(
                channel=channel_id,
                text=f"<@{requested_by}> Not enough active members to create pairs. Need at least 2 people."
            )
            return

        # Get recent pairing history
        recent_pairings = get_recent_pairings(channel_id)

        # Generate valid pairings
        pairs = find_valid_pairing(members, recent_pairings)

        if not pairs:
            client.chat_postMessage(
                channel=channel_id,
                text="Unable to generate pairings. Please try again."
            )
            return

        # Save to database
        save_pairings(channel_id, requested_by, pairs)

        # Format message
        lines = ["*Here are this week's pairings:*"]
        for pair in pairs:
            if len(pair) == 1:
                lines.append(f"• <@{pair[0]}> (solo this week)")
            else:
                tag_list = " + ".join([f"<@{uid}>" for uid in pair])
                lines.append(f"• {tag_list}")

        message = "\n".join(lines)

        # Post to Slack
        client.chat_postMessage(
            channel=channel_id,
            text=message
        )

    except Exception as e:
        print(f"Error handling /pairup: {e}")
        if not acknowledged:
            # ack() hasn't fired yet - this is the only way to report the error back
            ack(f"Sorry, something went wrong creating pairings: {str(e)}")
        else:
            # Already acked - a second ack() call raises, so report via a message instead
            client.chat_postMessage(
                channel=channel_id,
                text=f"<@{requested_by}> Sorry, something went wrong creating pairings: {str(e)}"
            )


# ---------------------------
# Start Socket Mode handler
# ---------------------------
if __name__ == "__main__":
    # Initialize database on startup
    init_db()
    print("Database initialized")
    print("Slack bot is running...")
    handler = SocketModeHandler(app, SLACK_APP_TOKEN)
    handler.start()
