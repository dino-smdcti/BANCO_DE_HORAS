"""OKR x Kanban glue.

The project already has objectives (the "Metas" / ``Accomplishment`` model) and
the Kanban cards (``TeamTask``). Instead of introducing a parallel OKR module,
this service derives an objective's progress from the cards linked to it:

* each linked card is a key result / initiative;
* a done card counts as 100%;
* an in-flight card counts by how much of its checklist is complete;
* cancelled cards are ignored.

When an objective has no linked cards the historic behaviour is kept: it is
100% when it has an end date, 0% otherwise. This keeps old data meaningful while
the team migrates to the Kanban-driven flow.
"""
from datetime import date

from src.config import TASK_STATUS_CANCELLED, TASK_STATUS_DONE


def task_completion_ratio(task) -> float | None:
        """Return 0..1 for a task card, or None when it is cancelled."""
        if task.status == TASK_STATUS_CANCELLED:
                return None
        if task.status == TASK_STATUS_DONE:
                return 1.0
        items = task.checklist_items or []
        if not items:
                return 0.0
        return sum(1 for item in items if item.done) / len(items)


def objective_progress(accomplishment, tasks, today: date = None) -> dict:
        """Aggregate the linked Kanban cards into a progress snapshot."""
        today = today or date.today()
        linked = [
                task for task in tasks
                if task.accomplishment_id == accomplishment.accomplishment_id
        ]
        linked.sort(key=lambda task: (task.created_at is None, task.created_at), reverse=True)
        active = [task for task in linked if task.status != TASK_STATUS_CANCELLED]
        completed = [
                task for task in active
                if (task_completion_ratio(task) or 0.0) >= 1.0
        ]

        if active:
                ratios = [task_completion_ratio(task) or 0.0 for task in active]
                percent = int(round((sum(ratios) / len(ratios)) * 100))
        else:
                percent = 100 if accomplishment.end_date else 0

        percent = max(0, min(100, percent))
        late = bool(
                accomplishment.target_date
                and accomplishment.target_date < today
                and not accomplishment.end_date
                and percent < 100
        )
        if accomplishment.end_date or percent >= 100:
                health = "achieved"
        elif late:
                health = "late"
        else:
                health = "on_track"

        return {
                "percent": percent,
                "health": health,
                "late": late,
                "linked_tasks": linked,
                "task_count": len(linked),
                "active_task_count": len(active),
                "completed_task_count": len(completed),
                "uses_tasks": bool(active),
        }


def objective_rollup(objectives, tasks, today: date = None) -> dict:
        """Summarise a list of objectives for dashboard headers."""
        progress = {
                objective.accomplishment_id: objective_progress(objective, tasks, today)
                for objective in objectives
        }
        return {
                "progress": progress,
                "total": len(objectives),
                "achieved": sum(1 for p in progress.values() if p["health"] == "achieved"),
                "late": sum(1 for p in progress.values() if p["health"] == "late"),
                "on_track": sum(1 for p in progress.values() if p["health"] == "on_track"),
                "linked_tasks": sum(p["task_count"] for p in progress.values()),
        }
