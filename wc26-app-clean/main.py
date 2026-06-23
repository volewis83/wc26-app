import asyncio
import requests
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import sqlite3
import os
import json
from dotenv import load_dotenv

load_dotenv()
API_KEY = os.getenv("API_KEY", "no_key_found")

# Global cache to serve live data instantly without hitting the API on every page load
live_data_cache = {
    "groups": {},
    "matches": [],
    "tournament_stats": {}
}

async def auto_sync_task():
    """Background task to fetch live scores every 5 minutes."""
    while True:
        try:
            print("Auto-syncing live scores...")
            url_standings = "https://api.zafronix.com/fifa/worldcup/v1/standings?year=2026"
            headers = {"X-API-Key": API_KEY}
            
            if API_KEY != "no_key_found":
                response_st = requests.get(url_standings, headers=headers)
                if response_st.status_code == 200:
                    live_data_cache["groups"] = response_st.json().get("groups", {})
                    
                response_m = requests.get("https://api.zafronix.com/fifa/worldcup/v1/matches?year=2026", headers=headers)
                if response_m.status_code == 200:
                    matches_data = response_m.json().get("data", [])
                    live_data_cache["matches"] = matches_data
                    
                    # Update real winners and grade brackets...
                    real_winners = {}
                    for m in matches_data:
                        m_no = m.get("matchNo")
                        if m_no and m_no >= 73 and m.get("status") == "finished":
                            hs = m.get("homeScore") or 0
                            away_s = m.get("awayScore") or 0
                            pens = m.get("penalties")
                            if pens:
                                hs += pens.get("home", 0)
                                away_s += pens.get("away", 0)
                            if hs > away_s: real_winners[str(m_no)] = 1
                            elif away_s > hs: real_winners[str(m_no)] = 2
                    
                    conn = sqlite3.connect("bracket.db")
                    c = conn.cursor()
                    c.execute("SELECT user_name, picks FROM brackets")
                    for user_name, picks_json in c.fetchall():
                        picks = json.loads(picks_json)
                        score = 0
                        for m_no_str, pick in picks.items():
                            if pick != 0 and m_no_str in real_winners and real_winners[m_no_str] == pick:
                                m_num = int(m_no_str)
                                pts = 10
                                if m_num >= 89: pts = 20
                                if m_num >= 97: pts = 40
                                if m_num >= 101: pts = 80
                                if m_num >= 103: pts = 160
                                score += pts
                        c.execute("UPDATE brackets SET score = ? WHERE user_name = ?", (score, user_name))
                    conn.commit()
                    conn.close()

                    # Calculate Stats
                    top_scorers, cards_tally, clean_sheets = {}, {}, {}
                    for m in matches_data:
                        if m.get("status") == "finished":
                            for g in m.get("goals", []):
                                scorer = g.get("scorer")
                                if scorer and "o.g" not in scorer.lower() and "own" not in g.get("type", "").lower():
                                    top_scorers[scorer] = top_scorers.get(scorer, 0) + 1
                            for c in m.get("cards", []):
                                player, color = c.get("player"), c.get("color")
                                if player:
                                    if player not in cards_tally: cards_tally[player] = {"yellow": 0, "red": 0}
                                    if color in ["yellow", "red"]: cards_tally[player][color] += 1
                            ht, at = m.get("homeTeam") or m.get("homeRef"), m.get("awayTeam") or m.get("awayRef")
                            hs, away_s = m.get("homeScore", 0), m.get("awayScore", 0)
                            if hs == 0 and at: clean_sheets[at] = clean_sheets.get(at, 0) + 1
                            if away_s == 0 and ht: clean_sheets[ht] = clean_sheets.get(ht, 0) + 1

                    live_data_cache["tournament_stats"] = {
                        "top_scorers": [{"name": k, "goals": v} for k,v in sorted(top_scorers.items(), key=lambda x: x[1], reverse=True)[:5]],
                        "clean_sheets": [{"team": k, "count": v} for k,v in sorted(clean_sheets.items(), key=lambda x: x[1], reverse=True)[:5]],
                        "cards": [{"name": k, "yellow": v["yellow"], "red": v["red"]} for k,v in sorted(cards_tally.items(), key=lambda x: (x[1]["red"]*2 + x[1]["yellow"]), reverse=True)[:5]]
                    }
        except Exception as e:
            print(f"Auto-sync failed: {e}")
            
        # Wait 5 minutes before checking again
        await asyncio.sleep(300)

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Start the background task when the server boots
    task = asyncio.create_task(auto_sync_task())
    yield
    # Cancel the task when the server shuts down
    task.cancel()

app = FastAPI(title="World Cup 2026 Bracket App", lifespan=lifespan)

def init_db():
    conn = sqlite3.connect("bracket.db")
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS brackets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_name TEXT UNIQUE,
                    picks TEXT,
                    score INTEGER DEFAULT 0
                )''')
    conn.commit()
    conn.close()

init_db()

app.mount("/static", StaticFiles(directory="static"), name="static")

class BracketSubmission(BaseModel):
    user_name: str
    picks: dict

@app.get("/")
def read_root():
    with open("static/index.html", "r") as f:
        return HTMLResponse(content=f.read())

@app.post("/api/submit")
def submit_bracket(sub: BracketSubmission):
    conn = sqlite3.connect("bracket.db")
    c = conn.cursor()
    try:
        c.execute("INSERT OR REPLACE INTO brackets (user_name, picks) VALUES (?, ?)", 
                  (sub.user_name, json.dumps(sub.picks)))
        conn.commit()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()
    return {"status": "success", "message": f"Bracket saved for {sub.user_name}!"}

@app.get("/api/leaderboard")
def get_leaderboard():
    conn = sqlite3.connect("bracket.db")
    c = conn.cursor()
    c.execute("SELECT user_name, score FROM brackets ORDER BY score DESC")
    results = [{"name": r[0], "score": r[1]} for r in c.fetchall()]
    conn.close()
    return results

@app.get("/api/sync")
def get_live_scores():
    if not live_data_cache["matches"]:
        return {"status": "loading", "message": "Still fetching first batch of live data..."}
        
    return {
        "status": "success", 
        "message": "Live data synced!",
        "groups": live_data_cache.get("groups", {}),
        "matches": live_data_cache.get("matches", []),
        "tournament_stats": live_data_cache.get("tournament_stats", {})
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
