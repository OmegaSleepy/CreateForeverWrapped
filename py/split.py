import csv
import json
import re
from pathlib import Path
from datetime import datetime

INPUT_FILE = Path("source/discord_audit.json")
OUTPUT_DIR = Path("output")

OUTPUT_DIR.mkdir(exist_ok=True)

# --------------------------------------------------
# Regex patterns
# --------------------------------------------------

LOGIN_RE = re.compile(
    r"^(.+?)\s+се присъедини(?:\s+към сървъра)?!$"
)

LOGOUT_RE = re.compile(
    r"^(.+?)\s+напусна(?:\s+сървъра)?!$"
)

STARTUP_RE = re.compile(
    r"^(?:<@&\d+>\s*)?Сървър(?:ът|а)\s+(?:стартира\.|е включен\.|се стартира\.\.\.)(?:\s*Нападайте!)?$"
)

SHUTDOWN_RE = re.compile(
    r"^Сървър(?:ът|а)\s+(?:спря(?:\.\.\.| :-\(| :\()|се спира\.\.\.)$"
)

# Работи и след .strip("*"), както и при оригинални звездички
COMMAND_RE = re.compile(
    r"^(.+?)\s+\*\*(?:изпълни|executed command)\*\*:\s*\*?(.*?)\*?$",
    re.DOTALL
)

WAYPOINT_RE = re.compile(
    r"^(.+?):\s*xaero-waypoint:"
    r"([^:]*):([^:]*):([^:]*):([^:]*):([^:]*):"
    r"([^:]*):([^:]*):([^:]*):([^:]*)$"
)

KILL_RE = re.compile(
    r"^(.+?)\s+(was|were)\s+(.+?)(?:\s+using\s+\[(.+?)\])?$"
)

KILLER_RE = re.compile(
    r"^(?:was|were)\s+(?:slain by|shot by|blown up by|squashed by|run over by|processed by|impaled by|burned to a crisp while fighting)\s+(.+?)$"
)

def extract_killer(death_message: str) -> str:
    m = KILLER_RE.match(death_message.strip())
    return clean_username(m.group(1)) if m else ""

DEATH_PATTERNS = [
    ("fall", re.compile(r"^(.+?)\s+hit the ground too hard(?:\s+while trying to escape\s+(.+?))?$")),
    ("void", re.compile(r"^(.+?)\s+fell out of the world(?:\s+to escape\s+(.+?))?$")),
    ("kinetic", re.compile(r"^(.+?)\s+experienced kinetic energy(?:\s+whilst trying to escape\s+(.+?))?$")),
    ("explosion", re.compile(r"^(.+?)\s+blew up$")),
    ("fire", re.compile(r"^(.+?)\s+(?:went up in flames|burned to death)(?:\s+while fighting\s+(.+?))?$")),
    ("drowned", re.compile(r"^(.+?)\s+drowned(?:\s+whilst trying to escape\s+(.+?))?$")),
]

ADVANCEMENT_RE = re.compile(
    r"^(.+?)\s+постигна\s+\[(.+?)\]:(.*)$",
    re.DOTALL
)

# re.DOTALL позволява да хваща и чат съобщения с линкове и многоредови превюта
CHAT_RE = re.compile(r"^([^:\n]+):\s*(.*)$", re.DOTALL)


def clean_username(name: str) -> str:
    return name.replace(r"\_", "_").strip()


# --------------------------------------------------
# CSV helper
# --------------------------------------------------

def save_csv(filename, headers, rows):
    path = OUTPUT_DIR / filename

    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(headers)
        writer.writerows(rows)

    print(f"{filename}: {len(rows)} entries")


# --------------------------------------------------
# Load and filter data
# --------------------------------------------------

with INPUT_FILE.open("r", encoding="utf-8") as file:
    messages = json.load(file)

messages = [
    entry for entry in messages
    if datetime.fromisoformat(entry["timestamp"]).year == 2026
]

messages.sort(key=lambda entry: entry["timestamp"])

print(f"Loaded {len(messages)} messages from 2026.")

# --------------------------------------------------
# Event collections
# --------------------------------------------------

sessions = []
lifecycle = []
commands = []
chat = []
waypoints = []
kills = []
deaths = []
advancements = []
hidden_advancements_count = 0

unmatched = []

# --------------------------------------------------
# Parse messages
# --------------------------------------------------

for entry in messages:
    original_message = entry["message"]
    message = original_message.strip()
    timestamp = entry["timestamp"]

    # Remove optional surrounding asterisks
    message = message.strip("*").strip()

    if not message:
        unmatched.append((timestamp, original_message))
        continue

    # Player login
    match = LOGIN_RE.fullmatch(message)
    if match:
        sessions.append([
            clean_username(match.group(1)),
            "in",
            timestamp
        ])
        continue

    # Player logout
    match = LOGOUT_RE.fullmatch(message)
    if match:
        sessions.append([
            clean_username(match.group(1)),
            "out",
            timestamp
        ])
        continue

    # Server startup
    match = STARTUP_RE.fullmatch(message)
    if match:
        lifecycle.append(["startup", timestamp])
        continue

    # Server shutdown
    match = SHUTDOWN_RE.fullmatch(message)
    if match:
        lifecycle.append(["shutdown", timestamp])
        continue

    # Commands
    match = COMMAND_RE.match(message)
    if match:
        username, command = match.groups()

        command = command.strip()
        parts = command.split(maxsplit=1)

        command_root = parts[0] if parts else ""
        command_args = parts[1] if len(parts) > 1 else ""

        commands.append([
            clean_username(username),
            command_root,
            command_args,
            timestamp
        ])
        continue

    # Xaero waypoints
    match = WAYPOINT_RE.fullmatch(message)
    if match:
        username = clean_username(match.group(1))
        fields = list(match.groups()[1:])

        waypoints.append([
            username,
            *fields,
            timestamp
        ])
        continue

    # Advancements (вкл. многоредови и Hidden Advancement)
    match = ADVANCEMENT_RE.fullmatch(message)
    if match:
        username, advancement, description = match.groups()
        desc_clean = description.strip()
        is_hidden = "(Hidden Advancement)" in desc_clean
        if is_hidden:
            hidden_advancements_count += 1

        advancements.append([
            clean_username(username),
            advancement.strip(),
            desc_clean,
            is_hidden,
            timestamp
        ])
        continue

    # Chat messages (преди death шаблоните, за да хваща и линкове/превюта)
    match = CHAT_RE.fullmatch(message)
    if match:
        username, content = match.groups()

        chat.append([
            clean_username(username),
            content.strip(),
            timestamp
        ])
        continue

    # Minecraft kills / PvP death messages
    match = KILL_RE.fullmatch(message)
    if match:
        victim, verb, description, weapon = match.groups()
        death_msg = f"{verb} {description.strip()}"
        killer = extract_killer(death_msg)

        kills.append([
            clean_username(victim),
            death_msg,
            killer,
            weapon or "",
            timestamp
        ])
        continue

    # Minecraft environment/other deaths -> deaths.csv
    matched_death = False
    for cause, pattern in DEATH_PATTERNS:
        m_death = pattern.fullmatch(message)
        if m_death:
            victim = clean_username(m_death.group(1))
            attacker = (
                clean_username(m_death.group(2))
                if m_death.lastindex and m_death.lastindex >= 2 and m_death.group(2)
                else ""
            )
            deaths.append([
                victim,
                cause,
                attacker,
                message,
                timestamp
            ])
            matched_death = True
            break
    if matched_death:
        continue

    # Unmatched messages
    unmatched.append((timestamp, original_message))


# --------------------------------------------------
# Export CSV files
# --------------------------------------------------

save_csv(
    "player_sessions.csv",
    ["username", "action", "timestamp"],
    sessions
)

save_csv(
    "server_lifecycle.csv",
    ["action", "timestamp"],
    lifecycle
)

save_csv(
    "commands.csv",
    ["username", "commandRoot", "commandArgs", "timestamp"],
    commands
)

save_csv(
    "chat.csv",
    ["username", "message", "timestamp"],
    chat
)

save_csv(
    "waypoints.csv",
    [
        "username", "waypointName", "initial",
        "x", "y", "z", "field1",
        "temporary", "field2", "waypointWorld",
        "timestamp"
    ],
    waypoints
)

save_csv(
    "kills.csv",
    ["victim", "deathMessage", "weapon", "timestamp"],
    kills
)

save_csv(
    "deaths.csv",
    ["username", "cause", "attacker", "message", "timestamp"],
    deaths
)

save_csv(
    "advancements.csv",
    ["username", "advancement", "advancementDescription", "isHidden", "timestamp"],
    advancements
)

# --------------------------------------------------
# Unmatched messages report
# --------------------------------------------------

save_csv(
    "unmatched.csv",
    ["timestamp", "message"],
    unmatched
)

print("\nExport complete!")
print(f"Output directory: {OUTPUT_DIR.resolve()}")
print(f"Hidden advancements counted: {hidden_advancements_count}")
print(f"Unmatched messages: {len(unmatched)}")