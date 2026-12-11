import os
import sqlite3
import uuid
import json
from pathlib import Path
from typing import List, Dict, Any, Optional
from datetime import datetime
from core.models import AgentProfile, StepLog, EvaluationResult, OrchestrationRun, TokenUsage

DB_PATH = Path(__file__).resolve().parent.parent / "orchestration.db"


def open_database() -> "Database":
    """MongoDB when MONGODB_URI is set (survives redeploys), else the local SQLite file."""
    if os.getenv("MONGODB_URI"):
        from core.mongo_database import MongoDatabase
        return MongoDatabase(os.environ["MONGODB_URI"], os.getenv("MONGODB_DB", "agent_orchestrator"))
    return Database()


def _chat_row(session_id: str, target: str, message: str, r: Dict[str, Any]) -> tuple:
    tokens = r.get("tokens") or {}
    return (session_id, target, r["sender"], message, r["reply"], tokens.get("total_tokens", 0), tokens.get("cost_usd", 0.0))

class Database:
    def __init__(self, db_file: Optional[Path] = None):
        self.db_path = db_file or DB_PATH
        self.init_db()

    def get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def init_db(self):
        """Initialize SQLite tables for agents, runs, steps, and evaluations."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            
            # Agents Registry
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS agents (
                name TEXT PRIMARY KEY,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                role TEXT NOT NULL,
                capabilities TEXT NOT NULL,
                description TEXT NOT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """)

            # Orchestration Runs
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                task TEXT NOT NULL,
                status TEXT NOT NULL,
                revisions_count INTEGER DEFAULT 0,
                total_tokens INTEGER DEFAULT 0,
                total_cost_usd REAL DEFAULT 0.0,
                final_output TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                completed_at TIMESTAMP
            );
            """)

            # Step-by-step Audit Logs
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS steps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                step_index INTEGER NOT NULL,
                sender TEXT NOT NULL,
                receiver TEXT NOT NULL,
                action TEXT NOT NULL,
                content TEXT NOT NULL,
                tokens_prompt INTEGER DEFAULT 0,
                tokens_completion INTEGER DEFAULT 0,
                tokens_total INTEGER DEFAULT 0,
                cost_usd REAL DEFAULT 0.0,
                metadata TEXT,
                timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (run_id) REFERENCES runs (run_id)
            );
            """)

            # Quality Evaluations & Feedback Loops
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS evaluations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                revision INTEGER NOT NULL,
                reviewer TEXT NOT NULL,
                score INTEGER NOT NULL,
                passed BOOLEAN NOT NULL,
                strengths TEXT,
                flaws TEXT,
                actionable_feedback TEXT,
                cost_usd REAL DEFAULT 0.0,
                timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (run_id) REFERENCES runs (run_id)
            );
            """)

            # Direct chat history (web /api/chat and chat.py): one row per agent reply
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS chats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                target TEXT NOT NULL,
                sender TEXT NOT NULL,
                prompt TEXT NOT NULL,
                reply TEXT NOT NULL,
                tokens_total INTEGER DEFAULT 0,
                cost_usd REAL DEFAULT 0.0,
                timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """)

            # Website directory: one reviewed site per URL, re-reviewing replaces it
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS sites (
                url TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                category TEXT NOT NULL,
                summary TEXT,
                score INTEGER NOT NULL,
                pros TEXT,
                cons TEXT,
                verdict TEXT,
                brief TEXT,
                tokens INTEGER DEFAULT 0,
                cost_usd REAL DEFAULT 0.0,
                reviewed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """)

            # People's reviews of a directory site; kept when the site is re-reviewed
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS site_reviews (
                id TEXT PRIMARY KEY,
                url TEXT NOT NULL,
                author TEXT NOT NULL,
                rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
                title TEXT NOT NULL,
                likes TEXT,
                dislikes TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """)
            conn.commit()

    def add_review(self, review: Dict[str, Any]):
        with self.get_connection() as conn:
            conn.execute("INSERT INTO site_reviews (id, url, author, rating, title, likes, dislikes) VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (uuid.uuid4().hex, review["url"], review["author"], review["rating"], review["title"],
                          review["likes"], review["dislikes"]))
            conn.commit()

    def get_reviews(self) -> List[Dict[str, Any]]:
        """All reviews, newest first."""
        with self.get_connection() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM site_reviews ORDER BY created_at DESC, rowid DESC")]

    def delete_review(self, review_id: str):
        with self.get_connection() as conn:
            conn.execute("DELETE FROM site_reviews WHERE id = ?", (review_id,))
            conn.commit()

    def save_site(self, site: Dict[str, Any]):
        with self.get_connection() as conn:
            conn.execute("""
            INSERT OR REPLACE INTO sites (url, name, category, summary, score, pros, cons, verdict, brief, tokens, cost_usd, reviewed_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)""", (
                site["url"], site["name"], site["category"], site["summary"], site["score"],
                json.dumps(site["pros"]), json.dumps(site["cons"]), site["verdict"], json.dumps(site["brief"]),
                site["tokens"], site["cost_usd"]))
            conn.commit()

    def get_sites(self, category: Optional[str] = None) -> List[Dict[str, Any]]:
        """Reviewed sites, best score first, optionally one category."""
        where, args = ("WHERE category = ?", (category,)) if category else ("", ())
        with self.get_connection() as conn:
            rows = conn.execute(f"SELECT * FROM sites {where} ORDER BY score DESC, name", args).fetchall()
        return [{**dict(r), "pros": json.loads(r["pros"] or "[]"), "cons": json.loads(r["cons"] or "[]"),
                 "brief": json.loads(r["brief"] or "{}")} for r in rows]

    def delete_site(self, url: str):
        with self.get_connection() as conn:
            conn.execute("DELETE FROM sites WHERE url = ?", (url,))
            conn.execute("DELETE FROM site_reviews WHERE url = ?", (url,))
            conn.commit()

    def register_agent(self, profile: AgentProfile):
        """Save or update agent capability discovery in database."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            # one row per agent letter: drop rows saved under an old label, e.g. "Agent A (ChatGPT)"
            letter = profile.name.split(" (")[0]
            cursor.execute("DELETE FROM agents WHERE name LIKE ? AND name != ?", (letter + " (%", profile.name))
            cursor.execute("""
            INSERT INTO agents (name, provider, model, role, capabilities, description, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(name) DO UPDATE SET
                provider=excluded.provider,
                model=excluded.model,
                role=excluded.role,
                capabilities=excluded.capabilities,
                description=excluded.description,
                updated_at=CURRENT_TIMESTAMP;
            """, (
                profile.name,
                profile.provider,
                profile.model,
                profile.role,
                json.dumps(profile.capabilities),
                profile.description
            ))
            conn.commit()

    def create_run(self, run: OrchestrationRun):
        """Create a new run entry."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT INTO runs (run_id, task, status, revisions_count, total_tokens, total_cost_usd, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                run.run_id,
                run.task,
                run.status,
                run.revisions_count,
                run.total_tokens,
                run.total_cost_usd,
                run.created_at.isoformat()
            ))
            conn.commit()

    def update_run(self, run: OrchestrationRun):
        """Update run statistics and completion state."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            UPDATE runs SET
                status = ?,
                revisions_count = ?,
                total_tokens = ?,
                total_cost_usd = ?,
                final_output = ?,
                completed_at = ?
            WHERE run_id = ?
            """, (
                run.status,
                run.revisions_count,
                run.total_tokens,
                run.total_cost_usd,
                run.final_output,
                run.completed_at.isoformat() if run.completed_at else None,
                run.run_id
            ))
            conn.commit()

    def log_step(self, run_id: str, step: StepLog):
        """Log an inter-agent message/action and token usage."""
        p_tokens = step.token_usage.prompt_tokens if step.token_usage else 0
        c_tokens = step.token_usage.completion_tokens if step.token_usage else 0
        t_tokens = step.token_usage.total_tokens if step.token_usage else 0
        cost = step.token_usage.cost_usd if step.token_usage else 0.0

        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT INTO steps (run_id, step_index, sender, receiver, action, content, tokens_prompt, tokens_completion, tokens_total, cost_usd, metadata)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                run_id,
                step.step_index,
                step.sender,
                step.receiver,
                step.action,
                step.content,
                p_tokens,
                c_tokens,
                t_tokens,
                cost,
                json.dumps(step.metadata)
            ))
            conn.commit()

    def log_evaluation(self, run_id: str, eval_res: EvaluationResult):
        """Log a quality evaluation."""
        cost = eval_res.token_usage.cost_usd if eval_res.token_usage else 0.0
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
            INSERT INTO evaluations (run_id, revision, reviewer, score, passed, strengths, flaws, actionable_feedback, cost_usd)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                run_id,
                eval_res.revision,
                eval_res.reviewer,
                eval_res.score,
                1 if eval_res.passed else 0,
                json.dumps(eval_res.strengths),
                json.dumps(eval_res.flaws),
                eval_res.actionable_feedback,
                cost
            ))
            conn.commit()

    def get_registered_agents(self) -> List[Dict[str, Any]]:
        """Retrieve all registered agents."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM agents ORDER BY updated_at DESC")
            rows = cursor.fetchall()
            return [
                {
                    "name": r["name"],
                    "provider": r["provider"],
                    "model": r["model"],
                    "role": r["role"],
                    "capabilities": json.loads(r["capabilities"]),
                    "description": r["description"],
                    "updated_at": r["updated_at"]
                }
                for r in rows
            ]

    def delete_runs(self, run_id: Optional[str] = None):
        """Delete one run, or every run when no id is given, with its steps and evaluations."""
        where, args = ("WHERE run_id = ?", (run_id,)) if run_id else ("", ())
        with self.get_connection() as conn:
            for table in ("steps", "evaluations", "runs"):
                conn.execute(f"DELETE FROM {table} {where}", args)
            conn.commit()

    def get_run_history(self, limit: int = 15) -> List[Dict[str, Any]]:
        """Retrieve recent runs."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (limit,))
            rows = cursor.fetchall()
            return [dict(r) for r in rows]

    def get_run_details(self, run_id: str) -> Optional[Dict[str, Any]]:
        """Fetch full run details including steps and evaluations."""
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,))
            run_row = cursor.fetchone()
            if not run_row:
                return None

            cursor.execute("SELECT * FROM steps WHERE run_id = ? ORDER BY step_index ASC", (run_id,))
            step_rows = cursor.fetchall()

            cursor.execute("SELECT * FROM evaluations WHERE run_id = ? ORDER BY revision ASC", (run_id,))
            eval_rows = cursor.fetchall()

            cursor.execute("""
            SELECT sender AS agent, COUNT(*) AS steps, SUM(tokens_prompt) AS prompt_tokens,
                   SUM(tokens_completion) AS completion_tokens, SUM(tokens_total) AS total_tokens,
                   ROUND(SUM(cost_usd), 6) AS cost_usd
            FROM steps WHERE run_id = ? GROUP BY sender
            """, (run_id,))
            usage_rows = cursor.fetchall()

            return {
                "run": dict(run_row),
                "steps": [dict(s) for s in step_rows],
                "evaluations": [dict(e) for e in eval_rows],
                "usage": [dict(u) for u in usage_rows]
            }

    def get_agent_metrics(self, period: str = "day", limit: int = 12) -> List[Dict[str, Any]]:
        """Per-agent score, pass rate, wins, tokens and cost, grouped by day, week or month (UTC)."""
        fmt = {"day": "%Y-%m-%d", "week": "%Y-W%W", "month": "%Y-%m"}[period]
        with self.get_connection() as conn:
            periods = [r[0] for r in conn.execute(
                "SELECT DISTINCT strftime(?, timestamp) AS p FROM steps ORDER BY p DESC LIMIT ?", (fmt, limit))]
            if not periods:
                return []
            marks = ",".join("?" * len(periods))
            rows: Dict[tuple, Dict[str, Any]] = {}

            def row(p, agent):
                return rows.setdefault((p, agent), {
                    "period": p, "agent": agent, "answers_reviewed": 0, "avg_score": None, "best_score": None,
                    "pass_rate": None, "first_try_pass_rate": None, "wins": 0, "tokens": 0, "cost_usd": 0.0,
                })

            # Scores: C's reviews (and older A/B cross-reviews) carry the author and evaluation in metadata
            for r in conn.execute(f"""
                SELECT strftime(?, timestamp) AS p, json_extract(metadata, '$.author') AS agent, COUNT(*) AS n,
                       ROUND(AVG(json_extract(metadata, '$.evaluation.score')), 1) AS avg_score,
                       MAX(json_extract(metadata, '$.evaluation.score')) AS best_score,
                       ROUND(100.0 * AVG(json_extract(metadata, '$.evaluation.passed')), 1) AS pass_rate,
                       ROUND(100.0 * AVG(CASE WHEN json_extract(metadata, '$.evaluation.revision') = 1
                             THEN json_extract(metadata, '$.evaluation.passed') END), 1) AS first_try
                FROM steps WHERE action IN ('CAPTAIN_RECOMMENDATIONS', 'SUPERVISOR_RECOMMENDATIONS', 'AUDIT_VERDICT') AND p IN ({marks})
                GROUP BY p, agent HAVING agent IS NOT NULL""", (fmt, *periods)):
                row(r["p"], r["agent"]).update(answers_reviewed=r["n"], avg_score=r["avg_score"], best_score=r["best_score"],
                                              pass_rate=r["pass_rate"], first_try_pass_rate=r["first_try"])
            for r in conn.execute(f"""
                SELECT strftime(?, timestamp) AS p, json_extract(metadata, '$.winner') AS agent, COUNT(*) AS n
                FROM steps WHERE action = 'WINNER_SELECTED' AND p IN ({marks}) GROUP BY p, agent HAVING agent IS NOT NULL""", (fmt, *periods)):
                row(r["p"], r["agent"])["wins"] = r["n"]
            for r in conn.execute(f"""
                SELECT strftime(?, timestamp) AS p, sender AS agent, SUM(tokens_total) AS tokens, ROUND(SUM(cost_usd), 6) AS cost
                FROM steps WHERE sender LIKE 'Agent %' AND sender NOT LIKE 'Agent C%' AND p IN ({marks})
                GROUP BY p, agent HAVING agent IS NOT NULL""", (fmt, *periods)):
                row(r["p"], r["agent"]).update(tokens=r["tokens"], cost_usd=r["cost"])
        return sorted(rows.values(), key=lambda r: (r["period"], r["agent"]), reverse=True)

    def log_chat(self, session_id: str, target: str, message: str, responses: List[Dict[str, Any]]):
        """Save every agent reply to a user message, with the message itself."""
        with self.get_connection() as conn:
            conn.executemany("""
            INSERT INTO chats (session_id, target, sender, prompt, reply, tokens_total, cost_usd)
            VALUES (?, ?, ?, ?, ?, ?, ?)""", [_chat_row(session_id, target, message, r) for r in responses])
            conn.commit()

    def log_a2a(self, record: Dict[str, Any]):
        """A2A calls already go to logs/a2a.jsonl; only the MongoDB store keeps a copy."""

    def get_chat_history(self, session_id: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
        """Chat replies oldest-first, for one session or the latest across all sessions."""
        where, args = ("WHERE session_id = ?", (session_id,)) if session_id else ("", ())
        with self.get_connection() as conn:
            rows = conn.execute(f"SELECT * FROM (SELECT * FROM chats {where} ORDER BY id DESC LIMIT ?) ORDER BY id",
                                (*args, limit)).fetchall()
            return [dict(r) for r in rows]

    def get_agent_history(self, letter: str, limit: int = 200) -> Dict[str, Any]:
        """Everything one agent ("A", "B", "C", ...) said or was told, newest first, plus its reviews."""
        like = f"Agent {letter.upper()}%"
        with self.get_connection() as conn:
            steps = conn.execute("""
                SELECT s.*, r.task FROM steps s LEFT JOIN runs r ON r.run_id = s.run_id
                WHERE s.sender LIKE ? OR s.receiver LIKE ? ORDER BY s.timestamp DESC, s.id DESC LIMIT ?""",
                (like, like, limit)).fetchall()
            chats = conn.execute("SELECT * FROM chats WHERE sender LIKE ? ORDER BY id DESC LIMIT ?", (like, limit)).fetchall()
            reviews = conn.execute("""
                SELECT run_id, timestamp, json_extract(metadata, '$.evaluation') AS evaluation FROM steps
                WHERE action IN ('CAPTAIN_RECOMMENDATIONS', 'SUPERVISOR_RECOMMENDATIONS', 'AUDIT_VERDICT')
                  AND json_extract(metadata, '$.author') LIKE ? ORDER BY timestamp DESC LIMIT ?""", (like, limit)).fetchall()
        return {
            "agent": letter.upper(),
            "steps": [dict(r) for r in steps],
            "chats": [dict(r) for r in chats],
            "reviews": [{**dict(r), "evaluation": json.loads(r["evaluation"] or "null")} for r in reviews],
        }

    def fail_run(self, run_id: str, error: str):
        """Mark a run FAILED so it never sits in a half-finished status."""
        with self.get_connection() as conn:
            conn.execute(
                "UPDATE runs SET status = 'FAILED', final_output = ?, completed_at = CURRENT_TIMESTAMP WHERE run_id = ?",
                (f"Error: {error}", run_id),
            )
            conn.commit()
