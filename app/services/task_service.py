from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import OpsTask


def step(label: str, status: str = "pending", detail: str = "") -> dict[str, Any]:
    return {"label": label, "status": status, "detail": detail}


async def create_task(
    session: AsyncSession,
    *,
    title: str,
    task_type: str,
    source: str,
    risk_level: str,
    plan: list[dict[str, Any]],
    server_id: int | None = None,
    batch_id: int | None = None,
    status: str = "queued",
) -> OpsTask:
    task = OpsTask(
        server_id=server_id or 1,
        batch_id=batch_id,
        title=title,
        task_type=task_type,
        source=source,
        risk_level=risk_level,
        status=status,
        plan=plan,
        steps=[],
        confirmations=[],
        result={},
    )
    session.add(task)
    await session.flush()
    await session.refresh(task)
    return task


async def set_task_state(
    session: AsyncSession,
    task: OpsTask,
    *,
    status: str,
    steps: list[dict[str, Any]] | None = None,
    result: dict[str, Any] | None = None,
    confirmations: list[dict[str, Any]] | None = None,
) -> OpsTask:
    task.status = status
    if steps is not None:
        task.steps = steps
    if status == "success" and task.plan:
        task.plan = [{**item, "status": "done"} for item in task.plan]
    if result is not None:
        task.result = result
    if confirmations is not None:
        task.confirmations = confirmations
    session.add(task)
    await session.flush()
    await session.refresh(task)
    return task
