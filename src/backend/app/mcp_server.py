"""Local MCP tools with server-owned user and sport scope."""
from datetime import datetime, timedelta, timezone
from mcp.server.fastmcp import FastMCP
from .store import Conflict, Store
from .models import ToolConfirmation
import os

mcp = FastMCP("sport-agent-local")


@mcp.tool()
def get_profile() -> dict:
    """Read the authenticated owner's request-scoped sport profile."""
    return Store(user_id=os.environ.get("SPORT_AGENT_OWNER", "legacy")).profile(os.environ.get("SPORT_AGENT_SPORT") or None)


@mcp.tool()
def get_training_history() -> dict:
    """Read actual submitted training records; never infer missing history."""
    store = Store(user_id=os.environ.get("SPORT_AGENT_OWNER", "legacy"))
    return {"sessions": store.sessions(20, sport=os.environ.get("SPORT_AGENT_SPORT") or None)}


@mcp.tool()
def get_current_plan() -> dict:
    """Read the confirmed plan, or return an empty object if none exists."""
    return Store(user_id=os.environ.get("SPORT_AGENT_OWNER", "legacy")).active_plan(os.environ.get("SPORT_AGENT_SPORT") or None) or {}


@mcp.tool()
def get_training_trend(days: int = 28, exercise: str = "") -> dict:
    """Summarize observed training data for the scoped owner and sport."""
    if not 1 <= days <= 365 or len(exercise) > 80:
        raise ValueError("Invalid trend parameters")
    sport = os.environ.get("SPORT_AGENT_SPORT") or None
    growth = Store(user_id=os.environ["SPORT_AGENT_OWNER"]).growth(sport)
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)

    def recent(points):
        kept = []
        for point in points:
            date = datetime.fromisoformat(point["date"])
            if (date if date.tzinfo else date.replace(tzinfo=timezone.utc)) >= cutoff:
                kept.append(point)
        return kept

    matched = [series for series in growth["strength"] if exercise and
               (exercise.casefold() in series["name"].casefold() or series["name"].casefold() in exercise.casefold())]
    if exercise:
        if len(matched) > 1 and not any(series["name"].casefold() == exercise.casefold() for series in matched):
            return {"status": "ambiguous", "exercise": exercise, "days": days,
                    "choices": [series["name"] for series in matched]}
        series = next((item for item in matched if item["name"].casefold() == exercise.casefold()),
                      matched[0] if matched else None)
        points, metric, label = recent(series["points"]) if series else [], "weight_kg", series["name"] if series else exercise
    else:
        points, metric, label = recent(growth["execution"]), "score", "训练执行评分"
        if growth["sport"] in ("badminton", "basketball") and (matches := recent(growth["matches"])):
            points = matches
            metric, label = "wins", "每次记录的胜场"
    public_points = [{key: point[key] for key in ("date", metric, "reps", "losses") if key in point} for point in points]
    return {"status": "ok" if points else "empty", "days": days, "exercise": exercise, "label": label,
            "metric": metric, "point_count": len(points), "points": public_points[-60:]}


if os.environ.get("SPORT_AGENT_CONFIRMED_TOOL") == "record_training_session":
    @mcp.tool()
    def record_training_session(run_id: str, minutes: int, difficulty: int, notes: str = "") -> dict:
        """Save the basic training record after explicit user confirmation."""
        owner = os.environ["SPORT_AGENT_OWNER"]
        values = ToolConfirmation(minutes=minutes, difficulty=difficulty, notes=notes)
        try:
            return {"run": Store(user_id=owner).resolve_training_tool(run_id, "confirm", values.model_dump())}
        except KeyError:
            return {"status": 404, "detail": "找不到该操作。"}
        except Conflict as exc:
            return {"status": 409, "detail": str(exc)}


if __name__ == "__main__":
    mcp.run(transport="stdio")
