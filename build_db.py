#!/usr/bin/env python3
"""Parse Questie TBC Lua databases into tbc.sqlite

Requires: pip install lupa
Inputs: Questie repo (sparse clone of Database/) + the four TBC db files.
See README / conversation notes. Rebuild when Questie ships DB fixes.
"""
import re, json, sqlite3, os
from lupa import LuaRuntime

lua = LuaRuntime(unpack_returned_tuples=True)
DB_DIR = os.path.dirname(os.path.abspath(__file__))
REPO = f"{DB_DIR}/qrepo/Database"

def extract_bracket_string(path, varname):
    """Extract the [[return {...}]] string assigned to varname and eval it in Lua."""
    text = open(path, encoding="utf-8").read()
    m = re.search(re.escape(varname) + r"\s*=\s*\[\[(.*?)\]\]", text, re.DOTALL)
    if not m:
        raise ValueError(f"{varname} not found in {path}")
    return lua.execute(m.group(1))

con = sqlite3.connect(f"{DB_DIR}/tbc.sqlite")
cur = con.cursor()
cur.executescript("""
DROP TABLE IF EXISTS quests; DROP TABLE IF EXISTS quest_starters; DROP TABLE IF EXISTS quest_enders;
DROP TABLE IF EXISTS quest_xp; DROP TABLE IF EXISTS npcs; DROP TABLE IF EXISTS npc_spawns;
DROP TABLE IF EXISTS items; DROP TABLE IF EXISTS item_drops; DROP TABLE IF EXISTS zones;
DROP TABLE IF EXISTS objects; DROP TABLE IF EXISTS object_spawns; DROP TABLE IF EXISTS quest_objectives;

CREATE TABLE zones (area_id INT PRIMARY KEY, ui_map_id INT, name TEXT);
CREATE TABLE quests (
  id INT PRIMARY KEY, name TEXT, required_level INT, quest_level INT,
  required_races INT, required_classes INT, zone_or_sort INT,
  pre_quest_single TEXT, pre_quest_group TEXT, next_quest_in_chain INT,
  exclusive_to TEXT, child_quests TEXT, in_group_with TEXT,
  source_item_id INT, special_flags INT, required_skill TEXT
);
CREATE TABLE quest_starters (quest_id INT, kind TEXT, entity_id INT);
CREATE TABLE quest_enders (quest_id INT, kind TEXT, entity_id INT);
CREATE TABLE quest_objectives (quest_id INT, kind TEXT, entity_id INT, note TEXT);
CREATE TABLE quest_xp (quest_id INT PRIMARY KEY, level INT, xp INT);
CREATE TABLE npcs (
  id INT PRIMARY KEY, name TEXT, sub_name TEXT, min_level INT, max_level INT,
  rank INT, zone_id INT, faction_id INT, friendly_to TEXT, npc_flags INT
);
CREATE TABLE npc_spawns (npc_id INT, zone_id INT, x REAL, y REAL);
CREATE TABLE objects (id INT PRIMARY KEY, name TEXT, zone_id INT);
CREATE TABLE object_spawns (object_id INT, zone_id INT, x REAL, y REAL);
CREATE TABLE items (
  id INT PRIMARY KEY, name TEXT, item_level INT, required_level INT,
  item_class INT, item_subclass INT, start_quest INT
);
CREATE TABLE item_drops (item_id INT, source_kind TEXT, source_id INT);
""")

# ---- Zones (from areaIdToUiMapId with names in comments) ----
zre = re.compile(r"\[(\d+)\]\s*=\s*(\d+),\s*--\s*(.+)")
for line in open(f"{REPO}/Zones/data/areaIdToUiMapId.lua", encoding="utf-8"):
    m = zre.search(line)
    if m:
        cur.execute("INSERT OR REPLACE INTO zones VALUES (?,?,?)",
                    (int(m.group(1)), int(m.group(2)), m.group(3).strip()))

# ---- Quest XP (plain Lua table) ----
text = open(f"{REPO}/QuestXP/DB/xpDB-tbc.lua", encoding="utf-8").read()
m = re.search(r"QuestXP\.db\s*=\s*(\{.*\n\})", text, re.DOTALL)
xp_tbl = lua.execute("return " + m.group(1))
for qid in list(xp_tbl.keys()):
    v = xp_tbl[qid]
    cur.execute("INSERT OR REPLACE INTO quest_xp VALUES (?,?,?)", (qid, v[1], v[2]))

# ---- Quests ----
qd = extract_bracket_string(f"{DB_DIR}/tbcQuestDB.lua", "QuestieDB.questData")
def tget(t, i):
    try: return t[i]
    except Exception: return None
def idlist(t):
    if t is None: return None
    return json.dumps([t[k] for k in list(t.keys())])

nq = 0
for qid in list(qd.keys()):
    q = qd[qid]
    name = tget(q,1); started = tget(q,2); finished = tget(q,3)
    skill = tget(q,18)
    cur.execute("INSERT OR REPLACE INTO quests VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
        qid, name, tget(q,4), tget(q,5), tget(q,6), tget(q,7), tget(q,17),
        idlist(tget(q,13)), idlist(tget(q,12)), tget(q,22),
        idlist(tget(q,16)), idlist(tget(q,14)), idlist(tget(q,15)),
        tget(q,11), tget(q,24),
        json.dumps([skill[1], tget(skill,2)]) if skill else None,
    ))
    if started:
        for kind, idx in (("npc",1),("object",2),("item",3)):
            sub = tget(started, idx)
            if sub:
                for k in list(sub.keys()):
                    cur.execute("INSERT INTO quest_starters VALUES (?,?,?)",(qid,kind,sub[k]))
    if finished:
        for kind, idx in (("npc",1),("object",2)):
            sub = tget(finished, idx)
            if sub:
                for k in list(sub.keys()):
                    cur.execute("INSERT INTO quest_enders VALUES (?,?,?)",(qid,kind,sub[k]))
    obj = tget(q,10)
    if obj:
        for kind, idx in (("creature",1),("object",2),("item",3)):
            sub = tget(obj, idx)
            if sub:
                for k in list(sub.keys()):
                    entry = sub[k]
                    eid = tget(entry,1); note = tget(entry,2)
                    if eid is not None:
                        cur.execute("INSERT INTO quest_objectives VALUES (?,?,?,?)",(qid,kind,eid,note))
    nq += 1

# ---- NPCs ----
nd = extract_bracket_string(f"{DB_DIR}/tbcNpcDB.lua", "QuestieDB.npcData")
nn, ns = 0, 0
for nid in list(nd.keys()):
    n = nd[nid]
    cur.execute("INSERT OR REPLACE INTO npcs VALUES (?,?,?,?,?,?,?,?,?,?)", (
        nid, tget(n,1), tget(n,14), tget(n,4), tget(n,5), tget(n,6),
        tget(n,9), tget(n,12), tget(n,13), tget(n,15)))
    spawns = tget(n,7)
    if spawns:
        for zid in list(spawns.keys()):
            coords = spawns[zid]
            for k in list(coords.keys()):
                c = coords[k]
                x, y = tget(c,1), tget(c,2)
                if x is not None and y is not None and x >= 0:
                    cur.execute("INSERT INTO npc_spawns VALUES (?,?,?,?)",(nid,zid,x,y))
                    ns += 1
    nn += 1

# ---- Objects ----
od = extract_bracket_string(f"{DB_DIR}/tbcObjectDB.lua", "QuestieDB.objectData")
no = 0
for oid in list(od.keys()):
    o = od[oid]
    cur.execute("INSERT OR REPLACE INTO objects VALUES (?,?,?)",(oid, tget(o,1), tget(o,5)))
    spawns = tget(o,4)
    if spawns and hasattr(spawns, 'keys'):
        for zid in list(spawns.keys()):
            coords = spawns[zid]
            for k in list(coords.keys()):
                c = coords[k]
                x, y = tget(c,1), tget(c,2)
                if x is not None and y is not None and x >= 0:
                    cur.execute("INSERT INTO object_spawns VALUES (?,?,?,?)",(oid,zid,x,y))
    no += 1

# ---- Items ----
itd = extract_bracket_string(f"{DB_DIR}/tbcItemDB.lua", "QuestieDB.itemData")
ni, ndrop = 0, 0
for iid in list(itd.keys()):
    it = itd[iid]
    cur.execute("INSERT OR REPLACE INTO items VALUES (?,?,?,?,?,?,?)", (
        iid, tget(it,1), tget(it,9), tget(it,10), tget(it,12), tget(it,13), tget(it,5)))
    for kind, idx in (("npc",2),("object",3),("item",4)):
        sub = tget(it, idx)
        if sub:
            for k in list(sub.keys()):
                cur.execute("INSERT INTO item_drops VALUES (?,?,?)",(iid,kind,sub[k]))
                ndrop += 1
    ni += 1

cur.executescript("""
CREATE INDEX idx_spawn_npc ON npc_spawns(npc_id);
CREATE INDEX idx_spawn_zone ON npc_spawns(zone_id);
CREATE INDEX idx_drops_item ON item_drops(item_id);
CREATE INDEX idx_qs ON quest_starters(quest_id);
CREATE INDEX idx_qe ON quest_enders(quest_id);
CREATE INDEX idx_qobj ON quest_objectives(quest_id);
""")
con.commit()
print(f"quests={nq} npcs={nn} spawns={ns} objects={no} items={ni} drops={ndrop}")
print(f"zones={cur.execute('select count(*) from zones').fetchone()[0]} xp={cur.execute('select count(*) from quest_xp').fetchone()[0]}")
