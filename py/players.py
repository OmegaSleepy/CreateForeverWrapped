import argparse
import csv
import json
import math
import re
import shutil
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


def parse_ts(raw: str) -> datetime | None:
    if not raw:
        return None
    s = raw.strip()
    if s.isdigit():
        val = int(s)
        if val > 10**11:
            val = val / 1000.0
        return datetime.fromtimestamp(val, tz=timezone.utc)
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def parse_hh_ss_seconds(raw: str) -> int:
    """Parses HH:SS (hours and seconds), or fallback HH:MM:SS / plain number."""
    s = (raw or "").strip()
    if not s:
        return 0
    if ":" in s:
        parts = [p.strip() for p in s.split(":")]
        try:
            if len(parts) == 2:
                hours = int(parts[0])
                secs = int(parts[1])
                return max(0, hours * 3600 + secs)
            if len(parts) == 3:
                hours = int(parts[0])
                mins = int(parts[1])
                secs = int(parts[2])
                return max(0, hours * 3600 + mins * 60 + secs)
        except ValueError:
            return 0
    try:
        return max(0, int(float(s)))
    except ValueError:
        return 0


def format_hh_mm(total_seconds: int) -> str:
    hours = total_seconds // 3600
    minutes = (total_seconds % 3600) // 60
    return f"{hours}:{minutes:02d}"


def humanize_id(mc_id: str) -> str:
    clean = mc_id.split(":", 1)[-1]
    return clean.replace("_", " ").strip().title()


def iter_csv_rows(path: Path):
    if not path.exists():
        print(f"[warn] Missing CSV: {path}")
        return
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            # Normalize keys stripped of whitespace
            cleaned = {
                (k.strip() if k is not None else ""): (v.strip() if isinstance(v, str) else v)
                for k, v in row.items()
            }
            yield cleaned


def load_name_map(path: Path) -> tuple[dict[str, str], dict[str, str]]:
    """Returns (uuid_to_username, username_to_uuid)."""
    uuid_to_user: dict[str, str] = {}
    user_to_uuid: dict[str, str] = {}
    if not path.exists():
        print(f"[warn] Missing name_map: {path}")
        return uuid_to_user, user_to_uuid

    data = json.loads(path.read_text(encoding="utf-8-sig"))
    entries: list[Any] = []
    if isinstance(data, dict) and isinstance(data.get("names"), list):
        entries = data["names"]
    elif isinstance(data, list):
        entries = data
    elif isinstance(data, dict):
        for k, v in data.items():
            if isinstance(v, str) and len(k) == 36 and "-" in k:
                entries.append({"uuid": k, "username": v})
            elif isinstance(v, str) and len(v) == 36 and "-" in v:
                entries.append({"uuid": v, "username": k})

    for entry in entries:
        if not isinstance(entry, dict):
            continue
        raw_uuid = str(entry.get("uuid") or "").strip().lower()
        raw_user = str(entry.get("username") or entry.get("name") or "").strip()
        if not raw_uuid or not raw_user:
            continue
        uuid_to_user[raw_uuid] = raw_user
        if raw_user.lower() != "none":
            user_to_uuid.setdefault(raw_user.lower(), raw_uuid)

    return uuid_to_user, user_to_uuid


def resolve_assets_root(assets_dir: Path | None) -> Path | None:
    if not assets_dir or not assets_dir.exists():
        return None
    if (assets_dir / "assets").is_dir():
        return assets_dir / "assets"
    return assets_dir


def load_lang_lookup(assets_root: Path | None) -> dict[str, str]:
    lookup: dict[str, str] = {}
    if not assets_root or not assets_root.exists():
        return lookup

    for lang_file in assets_root.rglob("en_us.json"):
        try:
            content = json.loads(lang_file.read_text(encoding="utf-8-sig"))
            if isinstance(content, dict):
                for k, v in content.items():
                    if isinstance(v, str):
                        lookup[k.lower()] = v
        except (json.JSONDecodeError, OSError):
            continue

    for lang_file in assets_root.rglob("en_us.lang"):
        try:
            for line in lang_file.read_text(encoding="utf-8-sig").splitlines():
                if "=" in line and not line.strip().startswith("#"):
                    k, v = line.split("=", 1)
                    lookup[k.strip().lower()] = v.strip()
        except OSError:
            continue

    return lookup


def resolve_display_name(mc_id: str, category: str, lang: dict[str, str]) -> str:
    if not mc_id:
        return "None"
    norm = mc_id.lower()
    ns, name = norm.split(":", 1) if ":" in norm else ("minecraft", norm)
    candidates = [
        norm,
        name,
        f"{category}.{ns}.{name}",
        f"block.{ns}.{name}",
        f"item.{ns}.{name}",
        f"entity.{ns}.{name}",
    ]
    for key in candidates:
        if key in lang:
            return lang[key]
    return humanize_id(mc_id)


def index_textures(assets_root: Path | None) -> dict[str, Path]:
    tex_map: dict[str, Path] = {}
    if not assets_root or not assets_root.exists():
        return tex_map

    for ns_dir in assets_root.iterdir():
        if not ns_dir.is_dir():
            continue
        tex_dir = ns_dir / "textures"
        if not tex_dir.is_dir():
            continue
        ns = ns_dir.name.lower()
        for png in tex_dir.rglob("*.png"):
            rel = png.relative_to(tex_dir).with_suffix("").as_posix().lower()
            tex_map[f"{ns}:{rel}"] = png
    return tex_map


def find_icon_for_id(
        mc_id: str,
        kind: str,
        assets_root: Path | None,
        tex_map: dict[str, Path],
) -> Path | None:
    if not mc_id or not assets_root or not assets_root.exists():
        return None
    norm = mc_id.lower()
    ns, name = norm.split(":", 1) if ":" in norm else ("minecraft", norm)

    for folder in (kind, "item", "block"):
        m_path = assets_root / ns / "models" / folder / f"{name}.json"
        if not m_path.exists():
            continue
        try:
            m_data = json.loads(m_path.read_text(encoding="utf-8-sig"))
            textures = m_data.get("textures", {})
            if isinstance(textures, dict):
                for tex_ref in textures.values():
                    if isinstance(tex_ref, str) and not tex_ref.startswith("#"):
                        t_key = tex_ref.lower() if ":" in tex_ref else f"{ns}:{tex_ref}".lower()
                        if t_key in tex_map:
                            return tex_map[t_key]
        except (json.JSONDecodeError, OSError):
            pass

    direct_keys = [
        f"{ns}:{kind}/{name}",
        f"{ns}:item/{name}",
        f"{ns}:block/{name}",
        f"{ns}:entity/{name}/{name}",
        f"{ns}:entity/{name}",
    ]
    for key in direct_keys:
        if key in tex_map:
            return tex_map[key]
    return None


def read_world_csv(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for row in iter_csv_rows(path):
        raw_user = (row.get("UUID") or row.get("uuid") or row.get("username") or "").strip()
        val = (row.get("Value") or row.get("value") or "").strip()
        if raw_user:
            out[raw_user.lower()] = val
    return out


def compute_streak(active_dates: set[str]) -> int:
    if not active_dates:
        return 0
    ordered = sorted(datetime.fromisoformat(d).date() for d in active_dates)
    best = 1
    current = 1
    for prev, curr in zip(ordered, ordered[1:]):
        if (curr - prev).days == 1:
            current += 1
            best = max(best, current)
        elif (curr - prev).days > 1:
            current = 1
    return best


def clean_dimension_label(raw_world: str) -> str:
    w = (raw_world or "").lower()
    if "nether" in w:
        return "The Nether"
    if "end" in w:
        return "The End"
    if "overworld" in w:
        return "Overworld"
    return raw_world.replace("Internal-", "").replace("-waypoints", "").replace("-", " ").title() or "Overworld"


def pick_archetype(p: dict[str, Any]) -> dict[str, str]:
    blocks_mined = p["crafting_and_blocks"]["total_mined"]
    blocks_placed = p["crafting_and_blocks"]["total_placed"]
    tools_broken = p["crafting_and_blocks"]["tools_broken"]
    travel_blocks = p["travel"]["total_blocks"]
    chats = p["social_and_commands"]["chat_messages"]
    pics = p["social_and_commands"]["pictures_taken"]
    waypoints_created = p["social_and_commands"]["waypoints_created"]
    farthest_wp = p["social_and_commands"].get("farthest_waypoint") or {}
    farthest_dist = float(farthest_wp.get("dist_xz") or 0.0)
    commands_used = sum(int(c.get("count") or 0) for c in p["social_and_commands"].get("top_commands", []))

    deaths = p["combat_and_deaths"]["total_deaths"]
    top_mob_kills = int((p["combat_and_deaths"].get("most_killed_mob") or {}).get("count") or 0)

    adv_count = p["advancements"]["count"]
    rarest_adv = p["advancements"].get("rarest") or {}
    rarest_holders = rarest_adv.get("holders_on_server")

    avg_session_mins = p["time"]["avg_session_minutes"]
    best_streak = p["time"]["best_streak_days"]

    if pics >= 50:
        return {
            "id": "shutterbug",
            "title": "The Shutterbug",
            "tagline": "Documented the year through dozens of snapshots.",
        }
    if rarest_holders == 1 or adv_count >= 30:
        return {
            "id": "lorehunter",
            "title": "The Lorehunter",
            "tagline": "Chased down milestones and claimed rare achievements.",
        }
    if waypoints_created >= 15 or farthest_dist >= 5000:
        return {
            "id": "wayfinder",
            "title": "The Wayfinder",
            "tagline": "Mapped distant horizons and pinned trails across the world.",
        }
    if top_mob_kills >= 500 and top_mob_kills > deaths * 10:
        return {
            "id": "monster_slayer",
            "title": "The Monster Slayer",
            "tagline": "Turned hostile nights into personal hunting grounds.",
        }
    if tools_broken >= 15:
        return {
            "id": "toolbreaker",
            "title": "The Toolbreaker",
            "tagline": "Wore gear down to splinters and shards in pursuit of progress.",
        }
    if commands_used >= 250:
        return {
            "id": "command_tinkerer",
            "title": "The Command Tinkerer",
            "tagline": "Lived half the year inside slash commands and shortcuts.",
        }
    if avg_session_mins >= 120 or best_streak >= 14:
        return {
            "id": "marathoner",
            "title": "The Marathoner",
            "tagline": "Built serious momentum with long sittings and steady streaks.",
        }
    if blocks_placed > blocks_mined * 1.15 and blocks_placed > 5000:
        return {
            "id": "architect",
            "title": "The Architect",
            "tagline": "Shaped the world one placed block at a time.",
        }
    if blocks_mined >= blocks_placed and blocks_mined > 8000:
        return {
            "id": "subterranean",
            "title": "The Subterranean",
            "tagline": "Carved deep tunnels and cleared out the stone.",
        }
    if travel_blocks > 150000:
        return {
            "id": "nomad",
            "title": "The Nomad",
            "tagline": "Always on the move across chunks and dimensions.",
        }
    if chats > 500:
        return {
            "id": "chronicler",
            "title": "The Chronicler",
            "tagline": "Kept the server chat alive all year.",
        }
    if deaths >= 20:
        return {
            "id": "respawn_regular",
            "title": "The Respawn Regular",
            "tagline": "Tested gravity, mobs, and luck without backing down.",
        }
    return {
        "id": "steady_hand",
        "title": "The Steady Hand",
        "tagline": "A reliable presence across the year's adventures.",
    }


def build(sources_dir: Path, assets_dir: Path | None, out_dir: Path) -> None:
    uuid_to_user, user_to_uuid = load_name_map(sources_dir / "name_map.json")
    assets_root = resolve_assets_root(assets_dir)
    lang_lookup = load_lang_lookup(assets_root)
    tex_map = index_textures(assets_root)

    out_skins = out_dir / "assets" / "skins"
    out_icons = out_dir / "assets" / "icons"
    out_skins.mkdir(parents=True, exist_ok=True)
    out_icons.mkdir(parents=True, exist_ok=True)

    for uuid_str in uuid_to_user:
        src_skin = sources_dir / "skins" / f"{uuid_str}.png"
        if src_skin.exists():
            shutil.copy2(src_skin, out_skins / f"{uuid_str}.png")

    def resolve_uuid(raw_name_or_uuid: str) -> str | None:
        key = (raw_name_or_uuid or "").strip().lower()
        if not key or key == "server":
            return None
        if key in uuid_to_user:
            return key
        return user_to_uuid.get(key)

    copied_icons: dict[str, str] = {}

    def export_icon(mc_id: str, kind: str) -> str | None:
        if not mc_id:
            return None
        cache_key = f"{kind}:{mc_id.lower()}"
        if cache_key in copied_icons:
            return copied_icons[cache_key]
        safe_name = re.sub(r"[^a-zA-Z0-9_-]", "_", f"{kind}_{mc_id.lower()}") + ".png"
        dst_png = out_icons / safe_name
        rel_path = f"assets/icons/{safe_name}"
        src_png = find_icon_for_id(mc_id, kind, assets_root, tex_map)
        if not src_png:
            if dst_png.is_file():
                copied_icons[cache_key] = rel_path
                return rel_path
            return None
        shutil.copy2(src_png, dst_png)
        copied_icons[cache_key] = rel_path
        return rel_path

    world_dir = sources_dir / "world"
    playtime_raw = read_world_csv(world_dir / "playtime.csv")
    mined_total_raw = read_world_csv(world_dir / "total_mined_blocks.csv")
    placed_total_raw = read_world_csv(world_dir / "total_placed_blocks.csv")
    top_block_raw = read_world_csv(world_dir / "most_mined_block.csv")
    top_block_cnt_raw = read_world_csv(world_dir / "most_mined_block_count.csv")
    top_tool_raw = read_world_csv(world_dir / "most_used_tool.csv")
    top_tool_cnt_raw = read_world_csv(world_dir / "most_used_tool_count.csv")
    tools_broken_raw = read_world_csv(world_dir / "tools_broken.csv")
    top_mob_raw = read_world_csv(world_dir / "most_killed_mob.csv")
    top_mob_cnt_raw = read_world_csv(world_dir / "most_killed_mob_count.csv")
    pics_raw = read_world_csv(world_dir / "pictures_taken.csv")

    travel_files = {
        p.stem.removeprefix("travel_minecraft_").removesuffix("_one_cm"): read_world_csv(p)
        for p in world_dir.glob("travel_minecraft_*_one_cm.csv")
    }

    discord_dir = sources_dir / "discord"
    lifecycle_events: list[tuple[datetime, str]] = []
    for row in iter_csv_rows(discord_dir / "server_lifecycle.csv"):
        dt = parse_ts(row.get("timestamp", ""))
        if dt:
            lifecycle_events.append((dt, (row.get("action") or "").strip().lower()))
    lifecycle_events.sort(key=lambda x: x[0])

    crash_windows: list[datetime] = []
    last_stop: datetime | None = None
    seen_start = False
    for dt, action in lifecycle_events:
        if action in {"stop", "shutdown", "stopping"} or "stop" in action or "shutdown" in action:
            last_stop = dt
        elif action in {"start", "startup", "starting"} or "start" in action:
            if seen_start and (last_stop is None or last_stop < dt):
                crash_windows.append(dt)
            seen_start = True

    session_rows: list[tuple[datetime, str, str]] = []
    for row in iter_csv_rows(discord_dir / "player_sessions.csv"):
        dt = parse_ts(row.get("timestamp", ""))
        uid = resolve_uuid(row.get("username", ""))
        if dt and uid:
            session_rows.append((dt, uid, (row.get("action") or "").strip().lower()))
    session_rows.sort(key=lambda x: x[0])

    open_session: dict[str, datetime] = {}
    last_activity: dict[str, datetime] = {}
    player_sessions: dict[str, list[tuple[datetime, datetime]]] = defaultdict(list)
    player_crashes: Counter[str] = Counter()

    def close_all_open(end_time: datetime, is_crash: bool) -> None:
        for uid, start_dt in list(open_session.items()):
            effective_end = min(end_time, last_activity.get(uid, end_time) + timedelta(minutes=2))
            if effective_end < start_dt:
                effective_end = start_dt
            player_sessions[uid].append((start_dt, effective_end))
            if is_crash:
                player_crashes[uid] += 1
            del open_session[uid]

    crash_idx = 0
    for dt, uid, action in session_rows:
        last_activity[uid] = dt
        while crash_idx < len(crash_windows) and crash_windows[crash_idx] <= dt:
            close_all_open(crash_windows[crash_idx], is_crash=True)
            crash_idx += 1

        if action in {"in", "join", "login", "connect"}:
            if uid in open_session:
                player_sessions[uid].append((open_session[uid], dt))
            open_session[uid] = dt
        elif action in {"out", "leave", "quit", "logout", "disconnect"}:
            if uid in open_session:
                player_sessions[uid].append((open_session[uid], dt))
                del open_session[uid]

    while crash_idx < len(crash_windows):
        close_all_open(crash_windows[crash_idx], is_crash=True)
        crash_idx += 1
    if open_session:
        fallback_end = max(last_activity.values(), default=datetime.now(timezone.utc))
        close_all_open(fallback_end, is_crash=False)

    co_online: dict[str, Counter[str]] = defaultdict(Counter)
    for uid, intervals in player_sessions.items():
        for s1, e1 in intervals:
            for other_uid, other_intervals in player_sessions.items():
                if uid == other_uid:
                    continue
                for s2, e2 in other_intervals:
                    start_ov = max(s1, s2)
                    end_ov = min(e1, e2)
                    if end_ov > start_ov:
                        co_online[uid][other_uid] += int((end_ov - start_ov).total_seconds() // 60)

    chat_counts: Counter[str] = Counter()
    whisper_counts: dict[str, Counter[str]] = defaultdict(Counter)
    command_counts: dict[str, Counter[str]] = defaultdict(Counter)
    death_causes: dict[str, Counter[str]] = defaultdict(Counter)
    death_messages: dict[str, list[str]] = defaultdict(list)
    victim_mob_deaths: dict[str, Counter[str]] = defaultdict(Counter)
    advancements_by_player: dict[str, list[tuple[datetime, str, str]]] = defaultdict(list)
    advancement_holders: dict[str, set[str]] = defaultdict(set)
    waypoints_by_player: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for row in iter_csv_rows(discord_dir / "chat.csv"):
        uid = resolve_uuid(row.get("username", ""))
        if uid:
            chat_counts[uid] += 1

    for row in iter_csv_rows(discord_dir / "commands.csv"):
        uid = resolve_uuid(row.get("username", ""))
        cmd = (row.get("commandRoot") or "").strip().lstrip("/").lower()
        args = (row.get("commandArgs") or "").strip()
        if uid and cmd:
            command_counts[uid][cmd] += 1
            if cmd in {"msg", "w", "tell", "whisper", "pm"} and args:
                target_name = args.split()[0]
                target_uid = resolve_uuid(target_name)
                if target_uid and target_uid != uid:
                    whisper_counts[uid][target_uid] += 1

    for row in iter_csv_rows(discord_dir / "deaths.csv"):
        uid = resolve_uuid(row.get("username", ""))
        if uid:
            cause = (row.get("cause") or "unknown").strip().lower()
            attacker = (row.get("attacker") or "").strip()
            msg = (row.get("message") or "").strip()
            death_causes[uid][cause] += 1
            if attacker:
                victim_mob_deaths[uid][attacker] += 1
            if msg and len(death_messages[uid]) < 5:
                death_messages[uid].append(msg)

    # kills.csv tracks victim + deathMessage + weapon when killed by mobs/entities
    for row in iter_csv_rows(discord_dir / "kills.csv"):
        uid = resolve_uuid(row.get("victim", ""))
        if uid:
            weapon_or_mob = (row.get("weapon") or "").strip()
            msg = (row.get("deathMessage") or "").strip()
            if weapon_or_mob:
                victim_mob_deaths[uid][weapon_or_mob] += 1
            if msg and len(death_messages[uid]) < 5:
                full_msg = f"{row.get('victim', '').strip()} {msg}".strip()
                if full_msg not in death_messages[uid]:
                    death_messages[uid].append(full_msg)

    for row in iter_csv_rows(discord_dir / "advancements.csv"):
        uid = resolve_uuid(row.get("username", ""))
        adv_name = (row.get("advancement") or "").strip()
        dt = parse_ts(row.get("timestamp", "")) or datetime.min.replace(tzinfo=timezone.utc)
        if uid and adv_name:
            display = resolve_display_name(adv_name, "advancements", lang_lookup) if ":" in adv_name else adv_name
            advancements_by_player[uid].append((dt, adv_name, display))
            advancement_holders[adv_name].add(uid)

    for row in iter_csv_rows(discord_dir / "waypoints.csv"):
        uid = resolve_uuid(row.get("username", ""))
        if uid:
            try:
                x = float(row.get("x") or 0)
                y = float(row.get("y") or 0)
                z = float(row.get("z") or 0)
            except ValueError:
                x, y, z = 0.0, 0.0, 0.0
            waypoints_by_player[uid].append({
                "name": row.get("waypointName") or "Waypoint",
                "dimension": clean_dimension_label(row.get("waypointWorld") or ""),
                "x": x,
                "y": y,
                "z": z,
                "dist_xz": round(math.hypot(x, z), 1),
            })

    players_out: dict[str, Any] = {}
    for uid, uname in uuid_to_user.items():
        if uname.lower() == "none":
            continue
        ukey = uname.lower()

        raw_pt = playtime_raw.get(ukey, "")
        if raw_pt:
            playtime_sec = parse_hh_ss_seconds(raw_pt)
        else:
            playtime_sec = sum(int((e - s).total_seconds()) for s, e in player_sessions[uid])

        cal: dict[str, int] = defaultdict(int)
        hour_buckets: Counter[str] = Counter()
        for s, e in player_sessions[uid]:
            secs = max(0, int((e - s).total_seconds()))
            cal[s.date().isoformat()] += secs
            h = s.hour
            if 5 <= h < 12:
                hour_buckets["Early Bird"] += 1
            elif 12 <= h < 18:
                hour_buckets["Afternoon Regular"] += 1
            elif 18 <= h < 24:
                hour_buckets["Evening Crew"] += 1
            else:
                hour_buckets["Night Owl"] += 1

        travel_modes: dict[str, float] = {}
        total_blocks = 0.0
        for mode, cmap in travel_files.items():
            try:
                blocks = round(float(cmap.get(ukey, 0)) / 100.0, 1)
            except ValueError:
                blocks = 0.0
            travel_modes[mode] = blocks
            total_blocks += blocks

        top_block_id = top_block_raw.get(ukey, "")
        top_tool_id = top_tool_raw.get(ukey, "")
        top_mob_id = top_mob_raw.get(ukey, "")

        advs = sorted(advancements_by_player[uid], key=lambda x: x[0])
        rarest_adv = None
        if advs:
            rarest_raw_id, rarest_title = min(
                ((a[1], a[2]) for a in advs),
                key=lambda item: len(advancement_holders.get(item[0], set())),
            )
            rarest_adv = {
                "title": rarest_title,
                "holders_on_server": len(advancement_holders.get(rarest_raw_id, set())),
            }

        top_whisper_uid = whisper_counts[uid].most_common(1)[0][0] if whisper_counts[uid] else None
        top_co_uid = co_online[uid].most_common(1)[0][0] if co_online[uid] else None

        wps = waypoints_by_player[uid]
        farthest_wp = max(wps, key=lambda w: w["dist_xz"]) if wps else None
        dim_counts = Counter(w["dimension"] for w in wps)

        def safe_int(d: dict[str, str], default: int = 0) -> int:
            try:
                return int(float(d.get(ukey, default)))
            except ValueError:
                return default

        sess_cnt = len(player_sessions[uid])
        total_deaths = max(sum(death_causes[uid].values()), sum(victim_mob_deaths[uid].values()))

        entry: dict[str, Any] = {
            "uuid": uid,
            "username": uname,
            "skin": f"assets/skins/{uid}.png" if (out_skins / f"{uid}.png").exists() else None,
            "time": {
                "playtime_seconds": playtime_sec,
                "playtime_formatted": format_hh_mm(playtime_sec),
                "days_active": len(cal),
                "session_count": sess_cnt,
                "avg_session_minutes": round((playtime_sec / 60.0) / sess_cnt, 1) if sess_cnt else 0.0,
                "best_streak_days": compute_streak(set(cal.keys())),
                "time_of_day_vibe": hour_buckets.most_common(1)[0][0] if hour_buckets else "Explorer",
                "crashes_survived": player_crashes[uid],
                "calendar": dict(sorted(cal.items())),
            },
            "crafting_and_blocks": {
                "total_mined": safe_int(mined_total_raw),
                "total_placed": safe_int(placed_total_raw),
                "most_mined_block": {
                    "id": top_block_id,
                    "name": resolve_display_name(top_block_id, "block", lang_lookup),
                    "count": safe_int(top_block_cnt_raw),
                    "icon": export_icon(top_block_id, "block"),
                },
                "most_used_tool": {
                    "id": top_tool_id,
                    "name": resolve_display_name(top_tool_id, "item", lang_lookup),
                    "count": safe_int(top_tool_cnt_raw),
                    "icon": export_icon(top_tool_id, "item"),
                },
                "tools_broken": safe_int(tools_broken_raw),
            },
            "travel": {
                "total_blocks": round(total_blocks, 1),
                "by_mode_blocks": travel_modes,
            },
            "combat_and_deaths": {
                "total_deaths": total_deaths,
                "top_death_cause": death_causes[uid].most_common(1)[0][0] if death_causes[uid] else None,
                "top_killer_entity": victim_mob_deaths[uid].most_common(1)[0][0] if victim_mob_deaths[uid] else None,
                "sample_death_messages": death_messages[uid],
                "most_killed_mob": {
                    "id": top_mob_id,
                    "name": resolve_display_name(top_mob_id, "entity", lang_lookup),
                    "count": safe_int(top_mob_cnt_raw),
                    "icon": export_icon(top_mob_id, "entity"),
                },
            },
            "advancements": {
                "count": len(advs),
                "first": {
                    "title": advs[0][2],
                    "timestamp": advs[0][0].isoformat(),
                } if advs else None,
                "rarest": rarest_adv,
            },
            "social_and_commands": {
                "chat_messages": chat_counts[uid],
                "top_whisper_target": {
                    "username": uuid_to_user[top_whisper_uid],
                    "uuid": top_whisper_uid,
                    "count": whisper_counts[uid][top_whisper_uid],
                } if top_whisper_uid else None,
                "top_co_online_player": {
                    "username": uuid_to_user[top_co_uid],
                    "uuid": top_co_uid,
                    "overlap_minutes": co_online[uid][top_co_uid],
                } if top_co_uid else None,
                "top_commands": [
                    {"command": cmd, "count": cnt}
                    for cmd, cnt in command_counts[uid].most_common(5)
                ],
                "waypoints_created": len(wps),
                "favorite_waypoint_dimension": dim_counts.most_common(1)[0][0] if dim_counts else None,
                "farthest_waypoint": farthest_wp,
                "pictures_taken": safe_int(pics_raw),
            },
        }
        entry["archetype"] = pick_archetype(entry)
        players_out[uid] = entry

    payload = {
        "meta": {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "player_count": len(players_out),
            "detected_crashes": len(crash_windows),
        },
        "players": players_out,
    }

    (out_dir / "players.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Minecraft SMP Wrapped JSON and assets.")
    parser.add_argument("--sources", type=Path, default=Path("sources"))
    parser.add_argument("--assets", type=Path, default=None, help="Root folder with lang files, models, and textures")
    parser.add_argument("--out", type=Path, default=Path("dist"))
    args = parser.parse_args()
    build(args.sources, args.assets, args.out)


if __name__ == "__main__":
    main()