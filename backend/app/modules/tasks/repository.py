# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Tasks data access layer."""

import uuid

from sqlalchemy import Select, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value
from sqlalchemy.orm.util import identity_key
from sqlalchemy.sql.elements import ClauseElement

from app.core.text_search import free_text_filter
from app.modules.tasks.models import Task
from app.modules.users.models import User


def _narrow(stmt: Select, search: str | None) -> Select:
    """Keep the tasks whose text or assignee, as the board shows it, holds every typed word."""
    assignee = (
        select(func.coalesce(func.nullif(func.trim(User.full_name), ""), User.email))
        .where(User.id == Task.responsible_id)
        .correlate(Task)
        .scalar_subquery()
    )
    clause = free_text_filter(
        search,
        [Task.title, Task.description, Task.result, assignee, Task.metadata_["assignee_name"].as_string()],
    )
    return stmt if clause is None else stmt.where(clause)


class TaskRepository:
    """Data access for Task models."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, task_id: uuid.UUID) -> Task | None:
        return await self.session.get(Task, task_id)

    async def list_for_project(
        self,
        project_id: uuid.UUID,
        *,
        current_user_id: str | None = None,
        offset: int = 0,
        limit: int = 50,
        task_type: str | None = None,
        status: str | None = None,
        priority: str | None = None,
        responsible_id: str | None = None,
        meeting_id: str | None = None,
        search: str | None = None,
    ) -> tuple[list[Task], dict[str, int]]:
        """One page of the project's tasks, and how many of the matching set stand in each status."""
        base = select(Task).where(Task.project_id == project_id)

        # Private task filtering: only the creator can see private tasks
        if current_user_id is not None:
            base = base.where(
                or_(
                    Task.is_private == False,  # noqa: E712
                    Task.created_by == current_user_id,
                )
            )
        else:
            base = base.where(Task.is_private == False)  # noqa: E712

        if task_type is not None:
            base = base.where(Task.task_type == task_type)
        if status is not None:
            base = base.where(Task.status == status)
        if priority is not None:
            base = base.where(Task.priority == priority)
        if responsible_id is not None:
            base = base.where(Task.responsible_id == responsible_id)
        if meeting_id is not None:
            base = base.where(Task.meeting_id == meeting_id)

        return await self._page(_narrow(base, search), offset, limit)

    async def _page(self, base: Select, offset: int, limit: int) -> tuple[list[Task], dict[str, int]]:
        matching = base.with_only_columns(Task.status, func.count()).group_by(Task.status)
        counts = {status: count for status, count in (await self.session.execute(matching)).all()}

        stmt = base.order_by(Task.created_at.desc()).offset(offset).limit(limit)
        result = await self.session.execute(stmt)
        return list(result.scalars().all()), counts

    async def list_for_user(
        self,
        user_id: str,
        *,
        offset: int = 0,
        limit: int = 50,
        status: str | None = None,
        task_type: str | None = None,
        search: str | None = None,
    ) -> tuple[list[Task], dict[str, int]]:
        """List tasks assigned to or created by a specific user.

        Private tasks are included only when the requesting user is the creator.
        """
        base = (
            select(Task)
            .where(
                or_(
                    Task.responsible_id == user_id,
                    # Include private tasks created by this user
                    Task.created_by == user_id,
                )
            )
            .where(
                or_(
                    Task.is_private == False,  # noqa: E712
                    Task.created_by == user_id,
                )
            )
        )
        if status is not None:
            base = base.where(Task.status == status)
        if task_type is not None:
            base = base.where(Task.task_type == task_type)

        return await self._page(_narrow(base, search), offset, limit)

    async def create(self, task: Task) -> Task:
        self.session.add(task)
        await self.session.flush()
        return task

    async def update_fields(self, task_id: uuid.UUID, **fields: object) -> None:
        stmt = update(Task).where(Task.id == task_id).values(**fields)
        await self.session.execute(stmt)
        await self.session.flush()
        instance = self.session.identity_map.get(identity_key(Task, task_id))
        if instance is None:
            return
        computed = [name for name, value in fields.items() if isinstance(value, ClauseElement)]
        for name, value in fields.items():
            if name not in computed:
                set_committed_value(instance, name, value)
        if computed:
            self.session.expire(instance, computed)

    async def delete(self, task_id: uuid.UUID) -> None:
        task = await self.get_by_id(task_id)
        if task is not None:
            await self.session.delete(task)
            await self.session.flush()
