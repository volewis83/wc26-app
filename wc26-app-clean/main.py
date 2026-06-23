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

app = FastAPI(title="World Cup 2026 Bracket App")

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

import requests

@app.post("/api/sync")
def sync_live_scores():
    if API_KEY == "no_key_found":
        raise HTTPException(status_code=400, detail="API Key not configured.")
        
    try:
        url_standings = "https://api.zafronix.com/fifa/worldcup/v1/standings?year=2026"
        headers = {"X-API-Key": API_KEY}
        response_st = requests.get(url_standings, headers=headers)
        response_st.raise_for_status()
        groups_data = response_st.json().get("groups", {})
        
        url_matches = "https://api.zafronix.com/fifa/worldcup/v1/matches?year=2026"
        response_m = requests.get(url_matches, headers=headers)
        response_m.raise_for_status()
        matches_data = response_m.json().get("data", [])
        
        # Calculate real winners for knockout matches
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
                
                if hs > away_s:
                    real_winners[str(m_no)] = 1
                elif away_s > hs:
                    real_winners[str(m_no)] = 2

        # Grade brackets
        conn = sqlite3.connect("bracket.db")
        c = conn.cursor()
        c.execute("SELECT user_name, picks FROM brackets")
        users = c.fetchall()
        
        for user_name, picks_json in users:
            picks = json.loads(picks_json)
            score = 0
            for m_no_str, pick in picks.items():
                if pick != 0 and m_no_str in real_winners:
                    if real_winners[m_no_str] == pick:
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
        
        return {
            "status": "success", 
            "message": "Live data synced and scores updated!",
            "groups": groups_data,
            "matches": matches_data
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch from API: {str(e)}")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)